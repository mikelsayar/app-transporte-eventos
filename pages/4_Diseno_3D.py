import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import numpy as np
import math
import json
from collections import defaultdict

st.set_page_config(page_title="Diseño Cableado 3D", page_icon="📐", layout="wide")
st.title("📐 Diseño de Cableado 3D: Touring Racks, Canales y Tiradas")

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
    "lk25 (12 ch)": 12,
    "NLT8 (4 ch)": 4,
    "NLT8 + BO 2xNLT4 (4 ch)": 4,
    "NLT4 (2 ch)": 2,
}

COLOR_CABLE = {
    "lk25 (12 ch)": "#38bdf8",              # Azul claro
    "NLT8 (4 ch)": "#fb923c",               # Naranja
    "NLT8 + BO 2xNLT4 (4 ch)": "#4ade80",   # Verde
    "NLT4 (2 ch)": "#e879f9",               # Magenta
}

# ==========================================
# 1. PARSER DXF PURO (ARRAYCALC 3DFACE)
# ==========================================
def parsear_dxf_arraycalc(contenido_texto):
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

    def color_de(nombre):
        for k, c in colores_capa.items():
            if k.lower() in nombre.lower():
                return c
        return "#e377c2"

    mallas_json = []
    sistemas = []

    for capa, caras in sorted(capa_caras.items()):
        color = color_de(capa)
        tri_verts, edge_verts = [], []
        for pts in caras:
            if len(pts) == 3:
                tri_verts.extend(pts[0] + pts[1] + pts[2])
            elif len(pts) >= 4:
                tri_verts.extend(pts[0] + pts[1] + pts[2])
                tri_verts.extend(pts[0] + pts[2] + pts[3])
            for k in range(len(pts)):
                edge_verts.extend(pts[k] + pts[(k + 1) % len(pts)])

        mallas_json.append({
            "name": capa, "color": color,
            "triangles": tri_verts, "edges": edge_verts
        })

        if "frame" in capa.lower():
            continue

        todos_pts = np.array([p for cara in caras for p in cara])
        if len(todos_pts) == 0:
            continue

        y_min, y_max = todos_pts[:, 1].min(), todos_pts[:, 1].max()
        if ("sub" in capa.lower() or "point" in capa.lower()) and (y_min < -1.0 and y_max > 1.0):
            for etiqueta, mascara in [(f"{capa} L", todos_pts[:, 1] < 0), (f"{capa} R", todos_pts[:, 1] >= 0)]:
                sub_pts = todos_pts[mascara]
                if len(sub_pts) > 0:
                    sistemas.append({
                        "name": etiqueta,
                        "origin": [round(float(sub_pts[:, 0].min()), 2), round(float(sub_pts[:, 1].mean()), 2), round(float(sub_pts[:, 2].mean()), 2)],
                        "color": color,
                        "flown": bool(sub_pts[:, 2].max() > 3.0)
                    })
        else:
            es_volado = bool(todos_pts[:, 2].max() > 3.0)
            z_anclaje = float(todos_pts[:, 2].max()) if es_volado else float(todos_pts[:, 2].mean())
            sistemas.append({
                "name": capa,
                "origin": [round(float(todos_pts[:, 0].min()), 2), round(float(todos_pts[:, 1].mean()), 2), round(z_anclaje, 2)],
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


def generar_tiradas_iniciales(sistemas_base, nombres_racks):
    """Crea una propuesta inicial editable según los sistemas detectados en el DXF."""
    filas = []
    r_l1 = nombres_racks[0]
    r_l2 = nombres_racks[1] if len(nombres_racks) > 1 else r_l1
    r_r1 = nombres_racks[2] if len(nombres_racks) > 2 else r_l1
    r_r2 = nombres_racks[3] if len(nombres_racks) > 3 else r_r1

    for s in sistemas_base:
        nom = s["name"]
        es_izq = s["origin"][1] <= 0
        if "mainarray" in nom.lower():
            rk_main = r_l1 if es_izq else r_r1
            rk_aux = r_l2 if es_izq else r_r2
            # Ejemplo típico: 6 cajas por lk25 + 3 cajas por NLT8
            filas.append({
                "Sistema": nom, "Touring": rk_main, "Caja": "KSL / GSL / XSL (2 ch)",
                "Modo": "1 caja/vía (AP)", "Cajas": 6, "Cable": "lk25 (12 ch)", "Pick": True
            })
            filas.append({
                "Sistema": nom, "Touring": rk_aux, "Caja": "KSL / GSL / XSL (2 ch)",
                "Modo": "1 caja/vía (AP)", "Cajas": 3, "Cable": "NLT8 (4 ch)", "Pick": True
            })
        elif "sub" in nom.lower():
            rk_sub = r_l2 if es_izq else r_r2
            filas.append({
                "Sistema": nom, "Touring": rk_sub, "Caja": "SL-SUB (2 ch)",
                "Modo": "1 caja/vía (AP)", "Cajas": 4, "Cable": "NLT8 + BO 2xNLT4 (4 ch)", "Pick": False
            })
        else:
            rk_gen = r_l2 if es_izq else r_r2
            filas.append({
                "Sistema": nom, "Touring": rk_gen, "Caja": "V / Y / T / M4 (1 ch)",
                "Modo": "1 caja/vía (AP)", "Cajas": 2, "Cable": "NLT4 (2 ch)", "Pick": s["flown"]
            })
    return pd.DataFrame(filas)


# ==========================================
# 2. BARRA LATERAL: ARCHIVOS Y ESCENARIO
# ==========================================
with st.sidebar:
    st.header("📂 1. Archivos ArrayCalc")
    archivo_dxf = st.file_uploader("Subir geometría (.dxf)", type=["dxf"])
    archivo_csv = st.file_uploader("Subir PartsList (.csv)", type=["csv"])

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

dxf_id = archivo_dxf.name if archivo_dxf is not None else "EJEMPLO"
if archivo_dxf is not None:
    texto_dxf = archivo_dxf.getvalue().decode("utf-8", errors="replace")
    mallas_dxf, sistemas_base = parsear_dxf_arraycalc(texto_dxf)
    st.sidebar.success(f"DXF cargado: {len(mallas_dxf)} capas 3D.")
else:
    mallas_dxf = []
    sistemas_base = [
        {"name": "MainArray L", "origin": [2.0, -7.0, 10.8], "color": "#1f77b4", "flown": True},
        {"name": "MainArray R", "origin": [2.0,  7.0, 10.8], "color": "#1f77b4", "flown": True},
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
# 3. TOURING RACKS (POSICIÓN Y CAPACIDAD)
# ==========================================
st.markdown("### 🎛️ 1. Touring Racks (Ubicación y Etapas)")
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
        "Touring": st.column_config.TextColumn("Nombre Touring Rack"),
        "Etapas": st.column_config.NumberColumn("Etapas (×4 ch)", min_value=1, max_value=12, step=1),
        "X": st.column_config.NumberColumn("X Fondo (m)", step=0.5),
        "Y": st.column_config.NumberColumn("Y Ancho (m)", step=0.5),
        "Z": st.column_config.NumberColumn("Z Alto (m)", step=0.5),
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

# ==========================================
# 4. TABLA DE TIRADAS (PATCH: QUÉ TOURING ALIMENTA QUÉ CAJAS)
# ==========================================
st.markdown("### 🔌 2. Patch de Tiradas (Qué Touring da servicio a cada grupo de cajas)")
st.caption("Puedes añadir varias filas para un mismo sistema (ej. 1× lk25 + 1× NLT8 en un array, o repartir 8 subs como 6 en L y 2 en R).")

if "df_tiradas" not in st.session_state or st.session_state.get("last_dxf_id") != dxf_id:
    st.session_state.df_tiradas = generar_tiradas_iniciales(sistemas_base, nombres_racks)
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
        "Pick": st.column_config.CheckboxColumn("Cable Pick"),
    }
)

# Calcular canales, mangueras y ocupación por Touring Rack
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
    usa_pick = bool(row.get("Pick", False))

    if not sis or sis not in sistemas_dict or not rk or pd.isna(cajas) or not caja or not cable:
        continue

    cajas = int(cajas)
    ch_por_caja = CANALES_POR_CAJA[caja]
    if modo == "Link x2 (2 cajas/vía)":
        canales_req = math.ceil(cajas / 2) * ch_por_caja
    else:
        canales_req = cajas * ch_por_caja

    cap_cable = CAPACIDAD_CABLE[cable]
    num_mangueras = math.ceil(canales_req / cap_cable)
    breakouts = num_mangueras if "BO" in cable else 0

    canales_usados_por_rack[rk] += canales_req

    resumen_patch.append({
        "Sistema": sis, "Touring": rk, "Cajas": f"{cajas}× {caja.split(' (')[0]}",
        "Canales": canales_req, "Cable": cable, "Mangueras": num_mangueras, "Breakouts": breakouts
    })

    tiradas_3d.append({
        "id": idx,
        "system": sis,
        "rack": rk,
        "cajasLabel": f"{cajas}× {caja.split(' (')[0]}",
        "channels": canales_req,
        "cableType": cable,
        "cableCount": num_mangueras,
        "breakouts": breakouts,
        "color": COLOR_CABLE.get(cable, "#ffffff"),
        "usePick": usa_pick
    })

# Panel de ocupación de cada Touring Rack
col_occ, col_res = st.columns([1.1, 1.4])
with col_occ:
    st.markdown("**📊 Ocupación por Touring Rack**")
    filas_occ = []
    for rk in racks_list:
        usados = canales_usados_por_rack.get(rk["name"], 0)
        libres = rk["channels"] - usados
        estado = "✅ OK" if libres >= 0 else f"⚠️ Faltan {abs(libres)} ch"
        filas_occ.append({
            "Touring": rk["name"],
            "Etapas": rk["amps"],
            "Capacidad": f"{rk['channels']} ch",
            "Usados": f"{usados} ch",
            "Libres": f"{libres} ch",
            "Estado": estado
        })
        rk["usedChannels"] = usados
    st.dataframe(pd.DataFrame(filas_occ), use_container_width=True, hide_index=True)
    if etapas_csv is not None:
        et_total = sum(r["amps"] for r in racks_list)
        st.caption(f"Etapas ubicadas: **{et_total}** | Etapas en CSV ArrayCalc: **{etapas_csv}**")

with col_res:
    st.markdown("**🧵 Resumen de Mangueras y Breakouts**")
    if resumen_patch:
        st.dataframe(pd.DataFrame(resumen_patch), use_container_width=True, hide_index=True)

# ==========================================
# 5. VISOR 3D INTERACTIVO EN THREE.JS
# ==========================================
st.markdown("### 🌐 3. Visor 3D Interactivo (Arrastra Touring Racks y Cable Picks)")

# Preparar 1 Cable Pick compartido por cada sistema que tenga al menos una tirada con Pick=True
sistemas_con_pick = {t["system"] for t in tiradas_3d if t["usePick"]}
sistemas_payload = []
for s in sistemas_base:
    ox, oy, oz = s["origin"]
    sistemas_payload.append({
        "name": s["name"],
        "origin": [ox, oy, oz],
        "color": s["color"],
        "hasPick": s["name"] in sistemas_con_pick,
        "pickPos": [round(ox - 2.0, 2), oy, round(max(1.0, oz - 0.5), 2)]
    })

payload = {
    "stage": {"anchoY": esc_ancho_y, "fondoX": esc_fondo_x, "altoZ": esc_alto_z},
    "margenCoca": margen_coca,
    "senoPick": seno_pick,
    "meshes": mallas_dxf,
    "racks": racks_list,
    "systems": sistemas_payload,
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
  #hud-help {{ top: 12px; left: 12px; max-width: 340px; line-height: 1.45; }}
  #hud-views {{ top: 12px; right: 12px; display: flex; gap: 6px; flex-wrap: wrap; }}
  #hud-selected {{ bottom: 12px; left: 12px; min-width: 250px; display: none; }}
  #hud-table {{ bottom: 12px; right: 12px; max-width: 560px; max-height: 270px; overflow-y: auto; }}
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
    • <b>Clic</b> en un <span style="color:#ff5c5c;">Touring Rack</span> o <span style="color:#f1c40f;">Cable Pick</span> → arrastra las flechas.<br>
    • <b>Leyenda cables:</b>
      <span style="color:#38bdf8;">■ lk25</span> &nbsp;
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
        <tr><th>Sistema</th><th>Touring</th><th>Cable</th><th>Real</th><th>Carga</th></tr>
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

// --- 3. TOURING RACKS ARRASTRABLES ---
const draggables = [];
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
  const boxMat = new THREE.MeshStandardMaterial({{ color: sobrecarga ? 0xff0044 : 0xd62728, roughness: 0.4 }});
  const box = new THREE.Mesh(boxGeo, boxMat);
  box.position.y = heightZ / 2;
  group.add(box);
  box.add(new THREE.LineSegments(new THREE.EdgesGeometry(boxGeo), new THREE.LineBasicMaterial({{ color: 0xffffff }})));

  group.userData = {{ type: 'rack', name: rk.name, amps: rk.amps, used: rk.usedChannels, cap: rk.channels }};
  box.userData = {{ parentGroup: group }};
  scene.add(group);
  draggables.push(box);
  rackObjects[rk.name] = group;
}});

// --- 4. SISTEMAS Y CABLE PICKS COMPARTIDOS ---
const sysOrigins = {{}};
const sysPicks = {{}};

DATA.systems.forEach((sys) => {{
  const origin3 = acToThree(sys.origin);
  sysOrigins[sys.name] = origin3;

  const origDot = new THREE.Mesh(
    new THREE.SphereGeometry(0.16, 12, 12),
    new THREE.MeshBasicMaterial({{ color: sys.color }})
  );
  origDot.position.copy(origin3);
  scene.add(origDot);

  if (sys.hasPick) {{
    const pickGroup = new THREE.Group();
    pickGroup.position.copy(acToThree(sys.pickPos));
    const pickGeo = new THREE.OctahedronGeometry(0.32, 0);
    const pickMesh = new THREE.Mesh(pickGeo, new THREE.MeshStandardMaterial({{ color: 0xf1c40f, emissive: 0x554400 }}));
    pickMesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(pickGeo), new THREE.LineBasicMaterial({{ color: 0x000000 }})));
    pickGroup.add(pickMesh);
    pickGroup.userData = {{ type: 'pick', name: `Cable Pick (${{sys.name}})` }};
    pickMesh.userData = {{ parentGroup: pickGroup }};
    scene.add(pickGroup);
    draggables.push(pickMesh);
    sysPicks[sys.name] = pickGroup;
  }}
}});

// --- 5. TIRADAS DE CABLE INDIVIDUALES ---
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
    const pickGroup = run.usePick ? sysPicks[run.system] : null;
    // Pequeño desplazamiento visual (5 cm) para distinguir tiradas paralelas
    const sep = ((offsetIdx % 5) - 2) * 0.05;
    const pts = [new THREE.Vector3(o.x + sep, o.y, o.z)];

    if (pickGroup) {{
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

    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span style="color:${{run.color}}">●</span> ${{run.system}}</td>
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