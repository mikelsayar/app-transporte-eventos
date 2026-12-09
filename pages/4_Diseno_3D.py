import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import numpy as np
import json
from collections import defaultdict

st.set_page_config(page_title="Diseño Cableado 3D", page_icon="📐", layout="wide")
st.title("📐 Diseño de Cableado 3D Interactivo (Three.js)")

# ==========================================
# 1. PARSER DXF PURO (ARRAYCALC 3DFACE)
# ==========================================
def parsear_dxf_arraycalc(contenido_texto):
    """
    Lee un DXF ASCII de ArrayCalc (3DFACE) en metros.
    Convención ArrayCalc: X = Fondo/Público, Y = Ancho (-L / +R), Z = Altura.
    """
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

    # Empaquetar mallas y aristas por capa para Three.js
    mallas_json = []
    sistemas = []

    for capa, caras in sorted(capa_caras.items()):
        color = color_de(capa)
        tri_verts = []
        edge_verts = []

        for pts in caras:
            if len(pts) == 3:
                tri_verts.extend(pts[0] + pts[1] + pts[2])
            elif len(pts) >= 4:
                tri_verts.extend(pts[0] + pts[1] + pts[2])
                tri_verts.extend(pts[0] + pts[2] + pts[3])
            for k in range(len(pts)):
                p1 = pts[k]
                p2 = pts[(k + 1) % len(pts)]
                edge_verts.extend(p1 + p2)

        mallas_json.append({
            "name": capa,
            "color": color,
            "triangles": tri_verts,
            "edges": edge_verts
        })

        # Ignorar frames como origen de cableado (se dibujan igual)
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

# Cargar DXF o ejemplo inicial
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

etapas_csv = None
if archivo_csv is not None:
    df_parts = leer_partslist_csv(archivo_csv)
    mask_amps = df_parts["Part name"].astype(str).str.upper().str.match(r"^D(80|40|20|12|6)\b")
    etapas_csv = int(df_parts.loc[mask_amps, "Cantidad"].sum())
    with st.expander("📦 Material detectado en PartsList CSV", expanded=False):
        st.dataframe(df_parts, use_container_width=True, hide_index=True)

# ==========================================
# 3. CONFIGURACIÓN INICIAL DE AMPRACKS Y ASIGNACIÓN
# ==========================================
st.markdown("### 🎛️ 1. Posiciones de Ampracks (Cantidad de etapas) y Asignación")
if "df_racks_3js" not in st.session_state:
    st.session_state.df_racks_3js = pd.DataFrame([
        {"Rack": "Amprack L", "Etapas": 6, "X": -4.0, "Y": -9.5, "Z": 0.0},
        {"Rack": "Amprack R", "Etapas": 6, "X": -4.0, "Y":  9.5, "Z": 0.0},
    ])

col_r, col_s = st.columns([1.3, 1.2])
with col_r:
    st.caption("Define tus racks y cuántas etapas lleva cada uno (luego podrás arrastrarlos en el 3D):")
    df_racks_edit = st.data_editor(
        st.session_state.df_racks_3js,
        num_rows="dynamic",
        use_container_width=True,
        key="editor_racks_3js",
        column_config={
            "Etapas": st.column_config.NumberColumn("Etapas", min_value=1, max_value=30, step=1),
            "X": st.column_config.NumberColumn("X Fondo", step=0.5),
            "Y": st.column_config.NumberColumn("Y Ancho", step=0.5),
            "Z": st.column_config.NumberColumn("Z Alto", step=0.5),
        }
    )
    etapas_tot = int(df_racks_edit["Etapas"].fillna(0).sum())
    msg_csv = f" | CSV: {etapas_csv} etapas" if etapas_csv is not None else ""
    st.info(f"**Total ubicado:** {etapas_tot} etapas ({etapas_tot * 4} canales){msg_csv}")

racks_list = []
for _, r in df_racks_edit.iterrows():
    if pd.notna(r["Rack"]):
        racks_list.append({
            "name": str(r["Rack"]),
            "amps": int(r["Etapas"]) if pd.notna(r["Etapas"]) else 3,
            "pos": [float(r["X"]), float(r["Y"]), float(r["Z"])]
        })

nombres_racks = [r["name"] for r in racks_list] if racks_list else ["Amprack L"]

with col_s:
    st.caption("Asigna a qué Rack va cada sistema y si lleva Cable Pick:")
    sistemas_config = []
    for idx, s in enumerate(sistemas_base):
        c_n, c_rk, c_pk = st.columns([1.4, 1.2, 0.8])
        c_n.markdown(f"**{s['name']}**")
        lado_def = 0 if s["origin"][1] <= 0 else (1 if len(nombres_racks) > 1 else 0)
        rack_sel = c_rk.selectbox("Rack", nombres_racks, index=lado_def, key=f"rk3_{idx}", label_visibility="collapsed")
        usa_pick = c_pk.checkbox("Pick", value=s["flown"], key=f"pk3_{idx}")
        ox, oy, oz = s["origin"]
        sistemas_config.append({
            "name": s["name"],
            "origin": [ox, oy, oz],
            "color": s["color"],
            "rack": rack_sel,
            "usePick": usa_pick,
            "pickPos": [round(ox - 2.0, 2), oy, round(max(1.0, oz - 0.5), 2)]
        })

# ==========================================
# 4. VISOR 3D INTERACTIVO EN THREE.JS
# ==========================================
st.markdown("### 🌐 2. Visor 3D Interactivo (Clic en un Rack o Cable Pick para arrastrarlo)")

payload = {
    "stage": {"anchoY": esc_ancho_y, "fondoX": esc_fondo_x, "altoZ": esc_alto_z},
    "margenCoca": margen_coca,
    "senoPick": seno_pick,
    "meshes": mallas_dxf,
    "racks": racks_list,
    "systems": sistemas_config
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
    position: absolute; background: rgba(20, 24, 32, 0.86);
    border: 1px solid rgba(255,255,255,0.14); border-radius: 8px;
    padding: 10px 12px; backdrop-filter: blur(6px); font-size: 12px;
  }}
  #hud-help {{ top: 12px; left: 12px; max-width: 340px; line-height: 1.45; }}
  #hud-views {{ top: 12px; right: 12px; display: flex; gap: 6px; flex-wrap: wrap; }}
  #hud-selected {{ bottom: 12px; left: 12px; min-width: 240px; display: none; }}
  #hud-table {{ bottom: 12px; right: 12px; max-width: 470px; max-height: 260px; overflow-y: auto; }}
  button {{
    background: #263042; color: #fff; border: 1px solid #3c4b66;
    border-radius: 5px; padding: 5px 9px; cursor: pointer; font-size: 11px; font-weight: 600;
  }}
  button:hover {{ background: #374660; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 6px; font-size: 11px; }}
  th, td {{ text-align: left; padding: 4px 6px; border-bottom: 1px solid rgba(255,255,255,0.1); }}
  th {{ color: #9fb3c8; font-weight: 600; }}
  .badge {{ display: inline-block; padding: 1px 6px; border-radius: 4px; background: #1f77b4; font-weight: 700; }}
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
    • <b>Clic</b> en un <span style="color:#ff5c5c;">Amprack</span> o <span style="color:#f1c40f;">Cable Pick</span> → arrastra las flechas.<br>
    • <b>Esc</b> o clic en el vacío → soltar selección.<br>
    • <b>Botón izq:</b> Rotar | <b>Botón der:</b> Mover cámara | <b>Rueda:</b> Zoom.
  </div>

  <div id="hud-views" class="hud">
    <button onclick="setView('foh')">Vista FOH</button>
    <button onclick="setView('top')">Planta</button>
    <button onclick="setView('side')">Lateral</button>
    <button onclick="toggleWireframe()">Cajas: Sólido/CAD</button>
  </div>

  <div id="hud-selected" class="hud"></div>

  <div id="hud-table" class="hud">
    <b>📏 Tiradas calculadas en vivo (incl. coca {margen_coca} m)</b>
    <table>
      <thead>
        <tr><th>Sistema</th><th>Rack</th><th>Real</th><th>Total</th><th>Tiro</th></tr>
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

// Conversión exacta ArrayCalc (X fondo, Y ancho, Z alto) <-> Three.js (x=Y, y=Z, z=X)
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

// Luces
scene.add(new THREE.AmbientLight(0xffffff, 0.7));
const dirLight = new THREE.DirectionalLight(0xffffff, 0.9);
dirLight.position.set(15, 25, 18);
scene.add(dirLight);

// Suelo y cuadrícula (1 cuadro = 1 metro)
const grid = new THREE.GridHelper(50, 50, 0x445566, 0x26303d);
scene.add(grid);
const axes = new THREE.AxesHelper(3);
scene.add(axes);

// Controles de cámara y transformación (arrastre)
const orbit = new OrbitControls(camera, renderer.domElement);
orbit.enableDamping = true;
orbit.target.set(0, 4, 0);

const transform = new TransformControls(camera, renderer.domElement);
transform.setMode('translate');
transform.setSize(0.85);
scene.add(transform);

transform.addEventListener('dragging-changed', (e) => {{
  orbit.enabled = !e.value;
}});

// --- 1. ESCENARIO DE REFERENCIA ---
const stg = DATA.stage;
const stageGeo = new THREE.BoxGeometry(stg.anchoY, stg.altoZ, stg.fondoX);
const stageMat = new THREE.MeshStandardMaterial({{ color: 0x4a5568, transparent: true, opacity: 0.45 }});
const stageMesh = new THREE.Mesh(stageGeo, stageMat);
stageMesh.position.set(0, stg.altoZ / 2, -stg.fondoX / 2);
scene.add(stageMesh);
const stageEdges = new THREE.LineSegments(
  new THREE.EdgesGeometry(stageGeo),
  new THREE.LineBasicMaterial({{ color: 0x90a4ae }})
);
stageMesh.add(stageEdges);

// --- 2. MALLAS REALES DEL DXF (CAJAS Y BUMPERS) ---
const dxfSolidMeshes = [];
DATA.meshes.forEach((m) => {{
  const triPos = [];
  for (let i = 0; i < m.triangles.length; i += 3) {{
    // ArrayCalc (X, Y, Z) -> Three (Y, Z, X)
    triPos.push(m.triangles[i + 1], m.triangles[i + 2], m.triangles[i]);
  }}
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(triPos, 3));
  geo.computeVertexNormals();
  const mat = new THREE.MeshStandardMaterial({{
    color: m.color, flatShading: true, side: THREE.DoubleSide, roughness: 0.55
  }});
  const mesh = new THREE.Mesh(geo, mat);
  scene.add(mesh);
  dxfSolidMeshes.push(mesh);

  const edgePos = [];
  for (let i = 0; i < m.edges.length; i += 3) {{
    edgePos.push(m.edges[i + 1], m.edges[i + 2], m.edges[i]);
  }}
  const eGeo = new THREE.BufferGeometry();
  eGeo.setAttribute('position', new THREE.Float32BufferAttribute(edgePos, 3));
  const eMat = new THREE.LineBasicMaterial({{ color: 0x0b0e14, transparent: true, opacity: 0.85 }});
  scene.add(new THREE.LineSegments(eGeo, eMat));
}});

// --- 3. AMPRACKS ARRASTRABLES ---
const draggables = [];
const rackObjects = {{}};

DATA.racks.forEach((rk) => {{
  const nRacks = Math.max(1, Math.ceil(rk.amps / 3));
  const widthY = 0.65 * nRacks;
  const heightZ = 1.05;
  const depthX = 0.8;

  const group = new THREE.Group();
  const pos3 = acToThree(rk.pos);
  group.position.copy(pos3);

  const boxGeo = new THREE.BoxGeometry(widthY, heightZ, depthX);
  const boxMat = new THREE.MeshStandardMaterial({{ color: 0xd62728, roughness: 0.4 }});
  const box = new THREE.Mesh(boxGeo, boxMat);
  box.position.y = heightZ / 2;
  group.add(box);
  box.add(new THREE.LineSegments(
    new THREE.EdgesGeometry(boxGeo),
    new THREE.LineBasicMaterial({{ color: 0xffffff }})
  ));

  group.userData = {{ type: 'rack', name: rk.name, amps: rk.amps }};
  box.userData = {{ parentGroup: group }};
  scene.add(group);
  draggables.push(box);
  rackObjects[rk.name] = group;
}});

// --- 4. SISTEMAS, CABLE PICKS ARRASTRABLES Y CABLES VIVOS ---
const cableEntries = [];

DATA.systems.forEach((sys) => {{
  const origin3 = acToThree(sys.origin);

  // Punto de origen en el array
  const origDot = new THREE.Mesh(
    new THREE.SphereGeometry(0.18, 12, 12),
    new THREE.MeshBasicMaterial({{ color: sys.color }})
  );
  origDot.position.copy(origin3);
  scene.add(origDot);

  // Cable Pick arrastrable (si aplica)
  let pickGroup = null;
  if (sys.usePick) {{
    pickGroup = new THREE.Group();
    pickGroup.position.copy(acToThree(sys.pickPos));
    const pickGeo = new THREE.OctahedronGeometry(0.32, 0);
    const pickMat = new THREE.MeshStandardMaterial({{ color: 0xf1c40f, emissive: 0x554400 }});
    const pickMesh = new THREE.Mesh(pickGeo, pickMat);
    pickMesh.add(new THREE.LineSegments(
      new THREE.EdgesGeometry(pickGeo),
      new THREE.LineBasicMaterial({{ color: 0x000000 }})
    ));
    pickGroup.add(pickMesh);
    pickGroup.userData = {{ type: 'pick', name: `Cable Pick (${{sys.name}})` }};
    pickMesh.userData = {{ parentGroup: pickGroup }};
    scene.add(pickGroup);
    draggables.push(pickMesh);
  }}

  // Línea 3D del cable
  const lineGeo = new THREE.BufferGeometry();
  const lineMat = new THREE.LineBasicMaterial({{ color: sys.color, linewidth: 2 }});
  const line = new THREE.Line(lineGeo, lineMat);
  scene.add(line);

  cableEntries.push({{ sys, origin3, pickGroup, line }});
}});

function redondearManguera(m) {{
  const est = [5, 10, 15, 20, 25, 30, 35, 40, 50, 60, 75, 100];
  for (const e of est) if (m <= e) return `${{e}} m`;
  return `${{Math.ceil(m / 10) * 10}} m`;
}}

function updateCablesAndTable() {{
  const tbody = document.getElementById('cable-tbody');
  tbody.innerHTML = '';

  cableEntries.forEach((entry) => {{
    const rkGroup = rackObjects[entry.sys.rack] || Object.values(rackObjects)[0];
    if (!rkGroup) return;

    const o = entry.origin3;
    const r = rkGroup.position;
    const pts = [o.clone()];

    if (entry.pickGroup) {{
      const p = entry.pickGroup.position;
      // Comba/seno entre array y cable pick
      const mid = new THREE.Vector3(
        (o.x + p.x) / 2,
        Math.max(0.5, Math.min(o.y, p.y) - DATA.senoPick),
        (o.z + p.z) / 2
      );
      pts.push(mid, p.clone());
      pts.push(new THREE.Vector3(p.x, 0.05, p.z)); // Bajada a plomo
      pts.push(new THREE.Vector3(r.x, 0.05, p.z)); // Suelo ancho (Y_ac)
      pts.push(new THREE.Vector3(r.x, 0.05, r.z)); // Suelo fondo (X_ac)
      pts.push(new THREE.Vector3(r.x, Math.max(0.5, r.y + 0.5), r.z));
    }} else {{
      pts.push(new THREE.Vector3(o.x, 0.05, o.z));
      pts.push(new THREE.Vector3(r.x, 0.05, o.z));
      pts.push(new THREE.Vector3(r.x, 0.05, r.z));
      pts.push(new THREE.Vector3(r.x, Math.max(0.5, r.y + 0.5), r.z));
    }}

    entry.line.geometry.setFromPoints(pts);

    // Calcular distancia real
    let dist = 0;
    for (let i = 0; i < pts.length - 1; i++) dist += pts[i].distanceTo(pts[i + 1]);
    const total = dist + DATA.margenCoca;

    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span style="color:${{entry.sys.color}}">●</span> ${{entry.sys.name}}</td>
      <td>${{entry.sys.rack}}</td>
      <td>${{dist.toFixed(1)}} m</td>
      <td><b>${{total.toFixed(1)}} m</b></td>
      <td><span class="badge">${{redondearManguera(total)}}</span></td>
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
  const extra = obj.userData.amps ? ` (${{obj.userData.amps}} etapas)` : '';
  box.style.display = 'block';
  box.innerHTML = `
    <b>Seleccionado:</b> ${{obj.userData.name}}${{extra}}<br>
    <span style="color:#9fb3c8;">Coordenadas ArrayCalc:</span>
    <b>X:</b> ${{ac[0].toFixed(2)}}m | <b>Y:</b> ${{ac[1].toFixed(2)}}m | <b>Z:</b> ${{ac[2].toFixed(2)}}m
  `;
}}

transform.addEventListener('objectChange', () => {{
  // Evitar que un objeto baje por debajo del suelo (y < 0)
  if (transform.object && transform.object.position.y < 0) {{
    transform.object.position.y = 0;
  }}
  updateCablesAndTable();
}});

// Raycaster para seleccionar Ampracks o Cable Picks con clic
const raycaster = new THREE.Raycaster();
const mouse = new THREE.Vector2();
let pointerDownPos = null;

renderer.domElement.addEventListener('pointerdown', (e) => {{
  pointerDownPos = {{ x: e.clientX, y: e.clientY }};
}});

renderer.domElement.addEventListener('pointerup', (e) => {{
  if (!pointerDownPos) return;
  const moved = Math.hypot(e.clientX - pointerDownPos.x, e.clientY - pointerDownPos.y);
  if (moved > 5) return; // Fue giro de cámara, no clic

  const rect = renderer.domElement.getBoundingClientRect();
  mouse.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
  mouse.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(mouse, camera);

  const hits = raycaster.intersectObjects(draggables, false);
  if (hits.length > 0) {{
    const targetGroup = hits[0].object.userData.parentGroup;
    transform.attach(targetGroup);
    updateSelectedHUD();
  }} else if (!transform.dragging) {{
    transform.detach();
    updateSelectedHUD();
  }}
}});

window.addEventListener('keydown', (e) => {{
  if (e.key === 'Escape') {{
    transform.detach();
    updateSelectedHUD();
  }}
}});

// Botones de cámara y estilo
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