import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import numpy as np
import math
import json
from collections import defaultdict, deque

st.set_page_config(page_title="Diseño Cableado 3D", page_icon="📐", layout="wide")
st.title("📐 Diseño de Cableado 3D: Multi-Array, Touring Racks y Cable Picks")

# ==========================================
# 0. REGLAS TÉCNICAS DE CAJAS Y CABLES (d&b)
# ==========================================
CANALES_POR_CAJA = {
    "KSL / GSL / XSL (2 ch)": 2,
    "SL-SUB (2 ch)": 2,
    "V-SUB / J-SUB / B22 (1 ch)": 1,
    "V / Y / T / M4 (1 ch)": 1,
}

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

# ==========================================
# 1. PARSER DXF CON DETECCIÓN MULTI-ARRAY 3D
# ==========================================
def agrupar_arrays_por_vertices(caras, umbral_m=0.12):
    """
    1) Une caras que comparten vértices (~2 cm) para reconstruir cada bloque/caja.
    2) Une bloques cuya distancia mínima vértice-a-vértice sea <= umbral_m (12 cm).
    Mantiene unido cada array (cajas a 3-5 mm) y separa Main, Outfill y Delays aunque cuelguen cerca.
    """
    if not caras:
        return []

    # Paso 1: componentes conectados por vértices compartidos (redondeo a 2 cm)
    vert_a_caras = defaultdict(list)
    for idx, pts in enumerate(caras):
        for p in pts:
            clave = (round(p[0] * 50), round(p[1] * 50), round(p[2] * 50))
            vert_a_caras[clave].append(idx)

    visitado = [False] * len(caras)
    bloques_caras = []
    bloques_pts = []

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
                clave = (round(p[0] * 50), round(p[1] * 50), round(p[2] * 50))
                for v in vert_a_caras[clave]:
                    if not visitado[v]:
                        visitado[v] = True
                        cola.append(v)
        bloques_caras.append(comp)
        bloques_pts.append(np.unique(np.array([p for f in comp for p in f]), axis=0))

    # Paso 2: fusionar bloques cuya distancia mínima real entre vértices <= umbral_m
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
                # Filtro rápido por bounding box antes de calcular distancias
                if np.any(min_u > max_v + umbral_m) or np.any(min_v > max_u + umbral_m):
                    continue
                dist_min = np.linalg.norm(pts_u[:, None, :] - pts_v[None, :, :], axis=2).min()
                if dist_min <= umbral_m:
                    vis_b[v] = True
                    cola.append(v)
        clusters.append(grupo)

    # Ordenar de mayor a menor nº de caras (Main #1, Outfill #2...)
    clusters.sort(key=len, reverse=True)
    return clusters


def parsear_dxf_arraycalc(contenido_texto, separar_suelo=False):
    lineas = [l.strip() for l in contenido_texto.splitlines()]
    escala = 0.001
    for i in range(len(lineas) - 2):
        if lineas[i] == "$INSUNITS":
            try:
                u = int(lineas[i + 2])
                escala = {4: 0.001, 5: 0.01, 6: 1.0}.get(u, 0.001)
            except ValueError:
                pass
            break

    in_entities = False
    i = 0
    capa_caras = defaultdict(list)
    entidad_actual = None
    capa_actual = "0"
    coords = {}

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
                entidad_actual = val
                capa_actual = "0"
                coords = {}
            elif code == "8":
                capa_actual = val
            elif code in ("10", "20", "30", "11", "21", "31", "12", "22", "32", "13", "23", "33"):
                try:
                    coords[int(code)] = float(val)
                except ValueError:
                    pass
        i += 2

    colores_capa = {
        "Frames": "#333333",
        "MainArray": "#1f77b4",
        "SUB": "#ff7f0e",
        "PointSource": "#2ca02c",
        "Outfill": "#9467bd",
        "Delay": "#17becf"
    }
    paleta_extra = ["#1f77b4", "#9467bd", "#17becf", "#e377c2", "#bcbd22"]

    def color_de(nombre):
        for k, c in colores_capa.items():
            if k.lower() in nombre.lower():
                return c
        return "#e377c2"

    mallas_json = []
    sistemas = []

    for capa, caras in sorted(capa_caras.items()):
        todos_capa = np.array([p for cara in caras for p in cara])
        if len(todos_capa) == 0:
            continue

        es_frame = "frame" in capa.lower()
        es_volado_capa = bool(todos_capa[:, 2].max() > 2.5)

        if es_frame:
            clusters = [(capa, caras)]
        elif es_volado_capa:
            # Volados: separar por distancia exacta entre vértices (12 cm)
            grupos = agrupar_arrays_por_vertices(caras, umbral_m=0.12)
            if len(grupos) == 1:
                clusters = [(capa, grupos[0])]
            else:
                clusters = [(f"{capa} #{idx_g + 1}", g) for idx_g, g in enumerate(grupos)]
        else:
            # Suelo (Subs / PointSource): agrupar por L y R salvo que el usuario pida separar cada caja
            if separar_suelo:
                grupos = agrupar_arrays_por_vertices(caras, umbral_m=0.15)
                clusters = [(f"{capa} #{idx_g + 1}", g) for idx_g, g in enumerate(grupos)]
            else:
                caras_l = [c for c in caras if np.mean([p[1] for p in c]) < 0]
                caras_r = [c for c in caras if np.mean([p[1] for p in c]) >= 0]
                clusters = []
                if caras_l and caras_r:
                    clusters.append((f"{capa} L", caras_l))
                    clusters.append((f"{capa} R", caras_r))
                elif caras_l:
                    clusters.append((capa, caras_l))
                elif caras_r:
                    clusters.append((capa, caras_r))

        for idx_c, (nombre_sys, grupo_caras) in enumerate(clusters):
            pts_c = np.array([p for cara in grupo_caras for p in cara])
            es_volado = bool(pts_c[:, 2].max() > 2.5)
            color = color_de(capa) if (not es_volado or idx_c == 0) else paleta_extra[idx_c % len(paleta_extra)]

            tri_verts, edge_verts = [], []
            for pts in grupo_caras:
                if len(pts) == 3:
                    tri_verts.extend(pts[0] + pts[1] + pts[2])
                elif len(pts) >= 4:
                    tri_verts.extend(pts[0] + pts[1] + pts[2])
                    tri_verts.extend(pts[0] + pts[2] + pts[3])
                for k in range(len(pts)):
                    edge_verts.extend(pts[k] + pts[(k + 1) % len(pts)])

            mallas_json.append({
                "name": nombre_sys, "color": color,
                "triangles": tri_verts, "edges": edge_verts
            })

            if es_frame:
                continue

            if es_volado:
                z_max = float(pts_c[:, 2].max())
                z_corte = z_max - max(0.4, (z_max - float(pts_c[:, 2].min())) * 0.25)
                top_pts = pts_c[pts_c[:, 2] >= z_corte]
                ox, oy, oz = float(top_pts[:, 0].min()), float(top_pts[:, 1].mean()), z_max
            else:
                ox, oy, oz = float(pts_c[:, 0].min()), float(pts_c[:, 1].mean()), float(pts_c[:, 2].mean())

            sistemas.append({
                "name": nombre_sys,
                "origin": [round(ox, 2), round(oy, 2), round(oz, 2)],
                "color": color,
                "flown": es_volado
            })

    return mallas_json, sistemas
    def leer_partslist_csv(archivo):
    df = pd.read_csv(archivo, sep=";")
    df["Total_num"] = pd.to_numeric(df["Total"], errors="coerce")
    origen_actual = ""
    origenes = []
    for _, row in df.iterrows():
        if pd.notna(row["Origin"]) and str(row["Origin"]).strip() != "--":
            origen_actual = str(row["Origin"]).strip()
        origenes.append(origen_actual)
    df["Bloque"] = origenes
    limpio = df[df["Total_num"].notna()][["Bloque", "d&b Part no.", "Part name", "Total_num"]].copy()
    limpio.rename(columns={"Total_num": "Cantidad"}, inplace=True)
    limpio["Cantidad"] = limpio["Cantidad"].astype(int)
    return limpio


def generar_picks_iniciales(sistemas_base):
    """Crea por defecto 1 Cable Pick en L y 1 en R situados detrás de los arrays volados."""
    volados_l = [s["origin"] for s in sistemas_base if s["flown"] and s["origin"][1] <= 0]
    volados_r = [s["origin"] for s in sistemas_base if s["flown"] and s["origin"][1] > 0]
    filas = []

    if volados_l:
        arr = np.array(volados_l)
        filas.append({
            "Motor Pick": "Pick L",
            "X": round(float(arr[:, 0].min()) - 2.0, 1),
            "Y": round(float(arr[:, 1].mean()), 1),
            "Z": round(max(1.0, float(arr[:, 2].max()) - 0.5), 1)
        })
    if volados_r:
        arr = np.array(volados_r)
        filas.append({
            "Motor Pick": "Pick R",
            "X": round(float(arr[:, 0].min()) - 2.0, 1),
            "Y": round(float(arr[:, 1].mean()), 1),
            "Z": round(max(1.0, float(arr[:, 2].max()) - 0.5), 1)
        })
    if not filas:
        filas = [
            {"Motor Pick": "Pick L", "X": 0.0, "Y": -7.5, "Z": 10.0},
            {"Motor Pick": "Pick R", "X": 0.0, "Y":  7.5, "Z": 10.0},
        ]
    return pd.DataFrame(filas)


def generar_tiradas_iniciales(sistemas_base, nombres_racks, nombres_picks):
    filas = []
    r_l1 = nombres_racks[0]
    r_l2 = nombres_racks[1] if len(nombres_racks) > 1 else r_l1
    r_r1 = nombres_racks[2] if len(nombres_racks) > 2 else r_l1
    r_r2 = nombres_racks[3] if len(nombres_racks) > 3 else r_r1

    pick_l = next((p for p in nombres_picks if p.endswith("L")), nombres_picks[0] if nombres_picks else DESEMBARCO_PLOMO)
    pick_r = next((p for p in nombres_picks if p.endswith("R")), nombres_picks[-1] if nombres_picks else DESEMBARCO_PLOMO)

    for s in sistemas_base:
        nom = s["name"]
        es_izq = s["origin"][1] <= 0
        des_def = (pick_l if es_izq else pick_r) if s["flown"] else DESEMBARCO_PLOMO

        if s["flown"]:
            rk_main = r_l1 if es_izq else r_r1
            rk_aux = r_l2 if es_izq else r_r2
            if "#2" in nom or "#3" in nom or "outfill" in nom.lower():
                filas.append({
                    "Sistema": nom, "Touring": rk_aux, "Caja": "KSL / GSL / XSL (2 ch)",
                    "Modo": "1 caja/vía (AP)", "Cajas": 6, "Cable": "LK25 (12 ch)", "Desembarco": des_def
                })
            else:
                filas.append({
                    "Sistema": nom, "Touring": rk_main, "Caja": "KSL / GSL / XSL (2 ch)",
                    "Modo": "1 caja/vía (AP)", "Cajas": 6, "Cable": "LK25 (12 ch)", "Desembarco": des_def
                })
                filas.append({
                    "Sistema": nom, "Touring": rk_aux, "Caja": "KSL / GSL / XSL (2 ch)",
                    "Modo": "1 caja/vía (AP)", "Cajas": 3, "Cable": "NLT8 (4 ch)", "Desembarco": des_def
                })
        elif "sub" in nom.lower():
            rk_sub = r_l2 if es_izq else r_r2
            filas.append({
                "Sistema": nom, "Touring": rk_sub, "Caja": "SL-SUB (2 ch)",
                "Modo": "1 caja/vía (AP)", "Cajas": 4, "Cable": "NLT8 + BO 2xNLT4 (4 ch)", "Desembarco": DESEMBARCO_PLOMO
            })
        else:
            rk_gen = r_l2 if es_izq else r_r2
            filas.append({
                "Sistema": nom, "Touring": rk_gen, "Caja": "V / Y / T / M4 (1 ch)",
                "Modo": "1 caja/vía (AP)", "Cajas": 2, "Cable": "NLT4 (2 ch)", "Desembarco": DESEMBARCO_PLOMO
            })
    return pd.DataFrame(filas)

# ==========================================
# 2. BARRA LATERAL: ARCHIVOS Y ESCENARIO
# ==========================================
with st.sidebar:
    st.header("📂 1. Archivos ArrayCalc")
    archivo_dxf = st.file_uploader("Subir geometría (.dxf)", type=["dxf"])
    archivo_csv = st.file_uploader("Subir PartsList (.csv)", type=["csv"])
    separar_suelo = st.checkbox("Separar cada caja de suelo individualmente", value=False)  # <-- AÑADE ESTA LÍNEA

    st.markdown("---")
    st.header("🎭 2. Escenario (Referencia)")
    c1, c2, c3 = st.columns(3)
    esc_ancho_y = c1.number_input("Ancho Y", value=16.0, step=1.0)
    esc_fondo_x = c2.number_input("Fondo X", value=10.0, step=1.0)
    esc_alto_z = c3.number_input("Alto Z", value=1.2, step=0.2)

    st.markdown("---")
    st.header("🔌 3. Márgenes de Cableado")
    margen_coca = st.number_input("Margen peinado / coca (m)", value=4.0, step=0.5)
    seno_pick = st.number_input("Comba/Seno Cable Pick (m)", value=1.5, step=0.5)

dxf_id = f"{archivo_dxf.name}_{separar_suelo}" if archivo_dxf is not None else "EJEMPLO"
if archivo_dxf is not None:
    texto_dxf = archivo_dxf.getvalue().decode("utf-8", errors="replace")
    mallas_dxf, sistemas_base = parsear_dxf_arraycalc(texto_dxf, separar_suelo=separar_suelo)  # <-- CAMBIO AQUÍ
    st.sidebar.success(f"DXF cargado: {len(sistemas_base)} sistemas independientes detectados.")
else:
    mallas_dxf = []
    sistemas_base = [
        {"name": "MainArray L", "origin": [2.0, -7.0, 10.8], "color": "#1f77b4", "flown": True},
        {"name": "Outfill L",   "origin": [1.0, -9.0, 10.0], "color": "#9467bd", "flown": True},
        {"name": "MainArray R", "origin": [2.0,  7.0, 10.8], "color": "#1f77b4", "flown": True},
        {"name": "Outfill R",   "origin": [1.0,  9.0, 10.0], "color": "#9467bd", "flown": True},
        {"name": "SUBArray L",  "origin": [-1.0, -8.0, 0.9], "color": "#ff7f0e", "flown": False},
        {"name": "SUBArray R",  "origin": [-1.0,  8.0, 0.9], "color": "#ff7f0e", "flown": False},
    ]

sistemas_dict = {s["name"]: s for s in sistemas_base}
nombres_sistemas = list(sistemas_dict.keys())

etapas_csv = None
if archivo_csv is not None:
    df_parts = leer_partslist_csv(archivo_csv)
    mask_amps = df_parts["Part name"].astype(str).str.upper().str.match(r"^D(80|40|20|12|6)\b")
    etapas_csv = int(df_parts.loc[mask_amps, "Cantidad"].sum())
    with st.expander("📦 Material detectado en PartsList CSV", expanded=False):
        st.dataframe(df_parts, use_container_width=True, hide_index=True)

# ==========================================
# 3. TOURING RACKS Y MOTORES CABLE PICK
# ==========================================
st.markdown("### 🎛️ 1. Touring Racks y Motores Cable Pick")
col_rk_ed, col_pk_ed = st.columns([1.3, 1.0])

with col_rk_ed:
    st.caption("**Touring Racks** (arrastrables en rojo en el 3D):")
    if "df_touring" not in st.session_state:
        st.session_state.df_touring = pd.DataFrame([
            {"Touring": "Touring L1", "Etapas": 3, "X": -4.0, "Y": -9.5,  "Z": 0.0},
            {"Touring": "Touring L2", "Etapas": 3, "X": -4.0, "Y": -10.5, "Z": 0.0},
            {"Touring": "Touring R1", "Etapas": 3, "X": -4.0, "Y":  9.5,  "Z": 0.0},
            {"Touring": "Touring R2", "Etapas": 3, "X": -4.0, "Y":  10.5, "Z": 0.0},
        ])
    df_touring_edit = st.data_editor(
        st.session_state.df_touring,
        num_rows="dynamic",
        use_container_width=True,
        key="editor_touring",
        column_config={
            "Touring": st.column_config.TextColumn("Nombre Touring"),
            "Etapas": st.column_config.NumberColumn("Etapas", min_value=1, max_value=12, step=1),
            "X": st.column_config.NumberColumn("X", step=0.5),
            "Y": st.column_config.NumberColumn("Y", step=0.5),
            "Z": st.column_config.NumberColumn("Z", step=0.5),
        }
    )

with col_pk_ed:
    st.caption("**Motores Cable Pick** (arrastrables en amarillo; varios arrays pueden compartir el mismo motor):")
    if "df_picks" not in st.session_state or st.session_state.get("last_dxf_picks") != dxf_id:
        st.session_state.df_picks = generar_picks_iniciales(sistemas_base)
        st.session_state.last_dxf_picks = dxf_id
    df_picks_edit = st.data_editor(
        st.session_state.df_picks,
        num_rows="dynamic",
        use_container_width=True,
        key=f"editor_picks_{dxf_id}",
        column_config={
            "Motor Pick": st.column_config.TextColumn("Nombre Motor"),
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

picks_list = []
for _, p in df_picks_edit.iterrows():
    if pd.notna(p["Motor Pick"]) and str(p["Motor Pick"]).strip():
        picks_list.append({
            "name": str(p["Motor Pick"]).strip(),
            "pos": [float(p["X"]), float(p["Y"]), float(p["Z"])]
        })

nombres_racks = [r["name"] for r in racks_list] if racks_list else ["Touring L1"]
nombres_picks = [p["name"] for p in picks_list]
opciones_desembarco = [DESEMBARCO_PLOMO] + nombres_picks

# ==========================================
# 4. TABLA DE TIRADAS (PATCH + ELECCIÓN DE DESEMBARCO)
# ==========================================
st.markdown("### 🔌 2. Patch de Tiradas y Desembarco")
st.caption("En **Desembarco** puedes elegir **A plomo (Sin Pick)** o asignar cualquier motor de la tabla superior (dos arrays pueden ir al mismo motor).")

if "df_tiradas" not in st.session_state or st.session_state.get("last_dxf_id") != dxf_id:
    st.session_state.df_tiradas = generar_tiradas_iniciales(sistemas_base, nombres_racks, nombres_picks)
    st.session_state.last_dxf_id = dxf_id

df_tiradas_edit = st.data_editor(
    st.session_state.df_tiradas,
    num_rows="dynamic",
    use_container_width=True,
    key=f"editor_tiradas_{dxf_id}",
    column_config={
        "Sistema": st.column_config.SelectboxColumn("Sistema (DXF)", options=nombres_sistemas, required=True),
        "Touring": st.column_config.SelectboxColumn("Touring Rack", options=nombres_racks, required=True),
        "Caja": st.column_config.SelectboxColumn("Modelo / Canales", options=list(CANALES_POR_CAJA.keys()), required=True),
        "Modo": st.column_config.SelectboxColumn("Modo / Linkeo", options=["1 caja/vía (AP)", "Link x2 (2 cajas/vía)"], required=True),
        "Cajas": st.column_config.NumberColumn("Nº Cajas", min_value=1, max_value=48, step=1, required=True),
        "Cable": st.column_config.SelectboxColumn("Tipo de Cable", options=list(CAPACIDAD_CABLE.keys()), required=True),
        "Desembarco": st.column_config.SelectboxColumn("Desembarco", options=opciones_desembarco, required=True),
    }
)

canales_usados_por_rack = defaultdict(int)
tiradas_3d = []
resumen_patch = []

for idx, row in df_tiradas_edit.iterrows():
    sis = row.get("Sistema")
    rk = row.get("Touring")
    caja = row.get("Caja")
    modo = row.get("Modo")
    cajas = row.get("Cajas")
    cable = row.get("Cable")
    desembarco = row.get("Desembarco") or DESEMBARCO_PLOMO

    if not sis or sis not in sistemas_dict or not rk or pd.isna(cajas) or not caja or not cable:
        continue

    cajas = int(cajas)
    ch_por_caja = CANALES_POR_CAJA[caja]
    canales_req = math.ceil(cajas / 2) * ch_por_caja if modo == "Link x2 (2 cajas/vía)" else cajas * ch_por_caja
    cap_cable = CAPACIDAD_CABLE[cable]
    num_mangueras = math.ceil(canales_req / cap_cable)
    breakouts = num_mangueras if "BO" in cable else 0

    canales_usados_por_rack[rk] += canales_req

    resumen_patch.append({
        "Sistema": sis, "Touring": rk, "Desembarco": desembarco,
        "Cajas": f"{cajas}× {caja.split(' (')[0]}",
        "Canales": canales_req, "Cable": cable, "Mangueras": num_mangueras, "BO": breakouts
    })

    tiradas_3d.append({
        "id": idx,
        "system": sis,
        "rack": rk,
        "desembarco": desembarco,
        "channels": canales_req,
        "cableType": cable,
        "cableCount": num_mangueras,
        "breakouts": breakouts,
        "color": COLOR_CABLE.get(cable, "#ffffff"),
    })

# Panel de ocupación por Touring Rack
col_occ, col_res = st.columns([1.05, 1.45])
with col_occ:
    st.markdown("**📊 Ocupación por Touring Rack**")
    filas_occ = []
    for rk in racks_list:
        usados = canales_usados_por_rack.get(rk["name"], 0)
        libres = rk["channels"] - usados
        filas_occ.append({
            "Touring": rk["name"], "Etapas": rk["amps"],
            "Cap": f"{rk['channels']} ch", "Usados": f"{usados} ch",
            "Libres": f"{libres} ch", "Estado": "✅ OK" if libres >= 0 else f"⚠️ -{abs(libres)} ch"
        })
        rk["usedChannels"] = usados
    st.dataframe(pd.DataFrame(filas_occ), use_container_width=True, hide_index=True)
    if etapas_csv is not None:
        st.caption(f"Etapas ubicadas: **{sum(r['amps'] for r in racks_list)}** | Etapas en CSV ArrayCalc: **{etapas_csv}**")

with col_res:
    st.markdown("**🧵 Resumen de Mangueras y Breakouts**")
    if resumen_patch:
        st.dataframe(pd.DataFrame(resumen_patch), use_container_width=True, hide_index=True)

# ==========================================
# 5. VISOR 3D INTERACTIVO EN THREE.JS
# ==========================================
st.markdown("### 🌐 3. Visor 3D Interactivo (Arrastra Touring Racks y Motores Cable Pick)")

payload = {
    "stage": {"anchoY": esc_ancho_y, "fondoX": esc_fondo_x, "altoZ": esc_alto_z},
    "margenCoca": margen_coca,
    "senoPick": seno_pick,
    "plomoLabel": DESEMBARCO_PLOMO,
    "meshes": mallas_dxf,
    "racks": racks_list,
    "picks": picks_list,
    "systems": sistemas_base,
    "runs": tiradas_3d
}
payload_json = json.dumps(payload)

html_threejs = f"""
<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  body {{ background: #141820; color: #f0f4f8; overflow: hidden; }}
  #container {{ position: relative; width: 100vw; height: 740px; }}
  canvas {{ display: block; width: 100%; height: 100%; }}
  .hud {{
    position: absolute; background: rgba(20, 24, 32, 0.88);
    border: 1px solid rgba(255,255,255,0.14); border-radius: 8px;
    padding: 10px 12px; backdrop-filter: blur(6px); font-size: 12px;
  }}
  #hud-help {{ top: 12px; left: 12px; max-width: 360px; line-height: 1.45; }}
  #hud-views {{ top: 12px; right: 12px; display: flex; gap: 6px; flex-wrap: wrap; }}
  #hud-selected {{ bottom: 12px; left: 12px; min-width: 250px; display: none; }}
  #hud-table {{ bottom: 12px; right: 12px; max-width: 600px; max-height: 270px; overflow-y: auto; }}
  button {{
    background: #263042; color: #fff; border: 1px solid #3c4b66;
    border-radius: 5px; padding: 5px 9px; cursor: pointer; font-size: 11px; font-weight: 600;
  }}
  button:hover {{ background: #374660; }}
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
    <b>Controles 3D:</b><br>
    • <b>Clic</b> en un <span style="color:#ff5c5c;">Touring Rack</span> o <span style="color:#f1c40f;">Motor Pick</span> → arrastra las flechas.<br>
    • <b>Leyenda:</b>
      <span style="color:#38bdf8;">■ LK25</span> &nbsp;
      <span style="color:#fb923c;">■ NLT8</span> &nbsp;
      <span style="color:#4ade80;">■ NLT8+BO</span> &nbsp;
      <span style="color:#e879f9;">■ NLT4</span>
  </div>

  <div id="hud-views" class="hud">
    <button onclick="setView('foh')">Vista FOH</button>
    <button onclick="setView('top')">Planta</button>
    <button onclick="setView('side')">Lateral</button>
    <button onclick="toggleWireframe()">Cajas: Sólido/CAD</button>
  </div>

  <div id="hud-selected" class="hud"></div>

  <div id="hud-table" class="hud">
    <b>📏 Lista de Tiradas en vivo (incl. coca {margen_coca} m)</b>
    <table>
      <thead>
        <tr><th>Sistema</th><th>Desembarco</th><th>Touring</th><th>Cable</th><th>Real</th><th>Carga</th></tr>
      </thead>
      <tbody id="cable-tbody"></tbody>
    </table>
  </div>
</div>

<script type="module">
import * as THREE from 'three';
import {{ OrbitControls }} from 'three/addons/controls/OrbitControls.js';
import {{ TransformControls }} from 'three/addons/controls/TransformControls.js';

const DATA = {payload_json};
const acToThree = (p) => new THREE.Vector3(p[1], p[2], p[0]);
const threeToAc = (v) => [v.z, v.x, v.y];

const container = document.getElementById('container');
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x141820);

const camera = new THREE.PerspectiveCamera(45, container.clientWidth / container.clientHeight, 0.1, 300);
camera.position.set(16, 14, 22);

const renderer = new THREE.WebGLRenderer({{ antialias: true }});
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

// --- 1. ESCENARIO ---
const stg = DATA.stage;
const stageGeo = new THREE.BoxGeometry(stg.anchoY, stg.altoZ, stg.fondoX);
const stageMesh = new THREE.Mesh(stageGeo, new THREE.MeshStandardMaterial({{ color: 0x4a5568, transparent: true, opacity: 0.45 }}));
stageMesh.position.set(0, stg.altoZ / 2, -stg.fondoX / 2);
scene.add(stageMesh);
stageMesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(stageGeo), new THREE.LineBasicMaterial({{ color: 0x90a4ae }})));

// --- 2. MALLAS DXF ---
const dxfSolidMeshes = [];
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
  scene.add(new THREE.LineSegments(eGeo, new THREE.LineBasicMaterial({{ color: 0x0b0e14, transparent: true, opacity: 0.85 }})));
}});

const draggables = [];

// --- 3. TOURING RACKS ARRASTRABLES ---
const rackObjects = {{}};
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
  draggables.push(box);
  rackObjects[rk.name] = group;
}});

// --- 4. MOTORES CABLE PICK INDEPENDIENTES Y COMPARTIBLES ---
const pickObjects = {{}};
DATA.picks.forEach((pk) => {{
  const pickGroup = new THREE.Group();
  pickGroup.position.copy(acToThree(pk.pos));
  const pickGeo = new THREE.OctahedronGeometry(0.34, 0);
  const pickMesh = new THREE.Mesh(pickGeo, new THREE.MeshStandardMaterial({{ color: 0xf1c40f, emissive: 0x554400 }}));
  pickMesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(pickGeo), new THREE.LineBasicMaterial({{ color: 0x000000 }})));
  pickGroup.add(pickMesh);
  pickGroup.userData = {{ type: 'pick', name: pk.name }};
  pickMesh.userData = {{ parentGroup: pickGroup }};
  scene.add(pickGroup);
  draggables.push(pickMesh);
  pickObjects[pk.name] = pickGroup;
}});

// --- 5. PUNTOS DE ORIGEN DE CADA ARRAY / SISTEMA ---
const sysOrigins = {{}};
DATA.systems.forEach((sys) => {{
  const origin3 = acToThree(sys.origin);
  sysOrigins[sys.name] = origin3;
  const origDot = new THREE.Mesh(
    new THREE.SphereGeometry(0.16, 12, 12),
    new THREE.MeshBasicMaterial({{ color: sys.color }})
  );
  origDot.position.copy(origin3);
  scene.add(origDot);
}});

// --- 6. TIRADAS DE CABLE ---
const runEntries = [];
DATA.runs.forEach((run, i) => {{
  const line = new THREE.Line(
    new THREE.BufferGeometry(),
    new THREE.LineBasicMaterial({{ color: run.color }})
  );
  scene.add(line);
  runEntries.push({{ run, line, offsetIdx: i }});
}});

function redondearManguera(m) {{
  const est = [5, 10, 15, 20, 25, 30, 35, 40, 50, 60, 75, 100];
  for (const e of est) if (m <= e) return `${{e}}m`;
  return `${{Math.ceil(m / 10) * 10}}m`;
}}

function updateCablesAndTable() {{
  const tbody = document.getElementById('cable-tbody');
  tbody.innerHTML = '';

  runEntries.forEach(({{ run, line, offsetIdx }}) => {{
    const o = sysOrigins[run.system];
    const rkGroup = rackObjects[run.rack];
    if (!o || !rkGroup) return;

    const r = rkGroup.position;
    const pickGroup = (run.desembarco && run.desembarco !== DATA.plomoLabel) ? pickObjects[run.desembarco] : null;
    const sep = ((offsetIdx % 5) - 2) * 0.05;
    const pts = [new THREE.Vector3(o.x + sep, o.y, o.z)];

    if (pickGroup) {{
      // Salto con seno/comba al motor compartido o individual + bajada a plomo
      const p = pickGroup.position;
      const mid = new THREE.Vector3(
        (o.x + p.x) / 2 + sep,
        Math.max(0.5, Math.min(o.y, p.y) - DATA.senoPick),
        (o.z + p.z) / 2
      );
      pts.push(mid, new THREE.Vector3(p.x + sep, p.y, p.z));
      pts.push(new THREE.Vector3(p.x + sep, 0.05, p.z));
      pts.push(new THREE.Vector3(r.x + sep, 0.05, p.z));
      pts.push(new THREE.Vector3(r.x + sep, 0.05, r.z));
      pts.push(new THREE.Vector3(r.x + sep, Math.max(0.5, r.y + 0.5), r.z));
    }} else {{
      // Bajada directa a plomo desde el array/caja al suelo
      pts.push(new THREE.Vector3(o.x + sep, 0.05, o.z));
      pts.push(new THREE.Vector3(r.x + sep, 0.05, o.z));
      pts.push(new THREE.Vector3(r.x + sep, 0.05, r.z));
      pts.push(new THREE.Vector3(r.x + sep, Math.max(0.5, r.y + 0.5), r.z));
    }}

    line.geometry.setFromPoints(pts);

    let dist = 0;
    for (let i = 0; i < pts.length - 1; i++) dist += pts[i].distanceTo(pts[i + 1]);
    const total = dist + DATA.margenCoca;
    const tiro = redondearManguera(total);
    const cableShort = run.cableType.split(' (')[0];
    const boTxt = run.breakouts > 0 ? ` + ${{run.breakouts}}×BO` : '';
    const desShort = pickGroup ? run.desembarco : 'A plomo';

    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span style="color:${{run.color}}">●</span> ${{run.system}}</td>
      <td>${{desShort}}</td>
      <td>${{run.rack}}</td>
      <td>${{cableShort}}</td>
      <td>${{dist.toFixed(1)}}m</td>
      <td><span class="badge">${{run.cableCount}}× ${{tiro}}${{boTxt}}</span></td>
    `;
    tbody.appendChild(tr);
  }});

  updateSelectedHUD();
}}

function updateSelectedHUD() {{
  const box = document.getElementById('hud-selected');
  const obj = transform.object;
  if (!obj) {{ box.style.display = 'none'; return; }}
  const ac = threeToAc(obj.position);
  const extra = obj.userData.amps
    ? ` (${{obj.userData.amps}} etapas · ${{obj.userData.used}}/${{obj.userData.cap}} ch)`
    : '';
  box.style.display = 'block';
  box.innerHTML = `
    <b>Seleccionado:</b> ${{obj.userData.name}}${{extra}}<br>
    <span style="color:#9fb3c8;">Coords ArrayCalc:</span>
    <b>X:</b> ${{ac[0].toFixed(2)}}m | <b>Y:</b> ${{ac[1].toFixed(2)}}m | <b>Z:</b> ${{ac[2].toFixed(2)}}m
  `;
}}

transform.addEventListener('objectChange', () => {{
  if (transform.object && transform.object.position.y < 0) transform.object.position.y = 0;
  updateCablesAndTable();
}});

const raycaster = new THREE.Raycaster();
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

  const hits = raycaster.intersectObjects(draggables, false);
  if (hits.length > 0) {{
    transform.attach(hits[0].object.userData.parentGroup);
    updateSelectedHUD();
  }} else if (!transform.dragging) {{
    transform.detach();
    updateSelectedHUD();
  }}
}});

window.addEventListener('keydown', (e) => {{
  if (e.key === 'Escape') {{ transform.detach(); updateSelectedHUD(); }}
}});

window.setView = (mode) => {{
  if (mode === 'foh')  {{ camera.position.set(0, 9, 26); orbit.target.set(0, 5, 0); }}
  if (mode === 'top')  {{ camera.position.set(0, 34, 0.1); orbit.target.set(0, 0, 0); }}
  if (mode === 'side') {{ camera.position.set(28, 8, 0); orbit.target.set(0, 5, 0); }}
  orbit.update();
}};

let solidVisible = true;
window.toggleWireframe = () => {{
  solidVisible = !solidVisible;
  dxfSolidMeshes.forEach(m => m.visible = solidVisible);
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

components.html(html_threejs, height=750, scrolling=False)