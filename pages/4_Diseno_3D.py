import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from collections import defaultdict

st.set_page_config(page_title="Diseño Cableado 3D", page_icon="📐", layout="wide")
st.title("📐 Visualizador 3D (ArrayCalc DXF + Desembarcos)")

# ==========================================
# 1. PARSER DXF PURO (SIN LIBRERÍAS EXTERNAS)
# ==========================================
def parsear_dxf_arraycalc(contenido_texto):
    """
    Lee un DXF ASCII de ArrayCalc (3DFACE), convierte unidades a metros
    y devuelve mallas por capa + puntos de anclaje sugeridos para cableado.
    Convención ArrayCalc: X = Fondo/Público, Y = Ancho (-L / +R), Z = Altura.
    """
    lineas = [l.strip() for l in contenido_texto.splitlines()]
    
    # Detectar unidades ($INSUNITS: 4 = mm, 5 = cm, 6 = m)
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
                    pts.append((
                        coords[base] * escala,
                        coords[base + 10] * escala,
                        coords.get(base + 20, 0.0) * escala
                    ))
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

    # Extraer orígenes de cableado automáticamente por capa
    sistemas = []
    colores_capa = {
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

    for capa, caras in sorted(capa_caras.items()):
        # Ignorar capas de frames como origen separado si ya existe el MainArray (se dibujan igual en 3D)
        if "frame" in capa.lower():
            continue

        todos_pts = np.array([p for cara in caras for p in cara])
        if len(todos_pts) == 0:
            continue

        # Si una capa de Subs o PointSource tiene bloques a ambos lados (L y R), separarlos automáticamente
        y_min, y_max = todos_pts[:, 1].min(), todos_pts[:, 1].max()
        if ("sub" in capa.lower() or "point" in capa.lower()) and (y_min < -1.0 and y_max > 1.0):
            for etiqueta, mascara in [(f"{capa} L", todos_pts[:, 1] < 0), (f"{capa} R", todos_pts[:, 1] >= 0)]:
                sub_pts = todos_pts[mascara]
                if len(sub_pts) > 0:
                    # Punto trasero central (mínimo X, centro Y, media Z)
                    sistemas.append({
                        "Sistema": etiqueta,
                        "X": round(float(sub_pts[:, 0].min()), 2),
                        "Y": round(float(sub_pts[:, 1].mean()), 2),
                        "Z": round(float(sub_pts[:, 2].mean()), 2),
                        "Color": color_de(capa)
                    })
        else:
            # Para arrays volados, el mazo sale de la parte trasera superior
            z_anclaje = float(todos_pts[:, 2].max()) if todos_pts[:, 2].max() > 3.0 else float(todos_pts[:, 2].mean())
            sistemas.append({
                "Sistema": capa,
                "X": round(float(todos_pts[:, 0].min()), 2),
                "Y": round(float(todos_pts[:, 1].mean()), 2),
                "Z": round(z_anclaje, 2),
                "Color": color_de(capa)
            })

    return capa_caras, pd.DataFrame(sistemas)


def leer_partslist_csv(archivo):
    """Lee el PartsList CSV de ArrayCalc separado por punto y coma."""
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
# 2. CÁLCULO DE RUTAS 3D (EJES ARRAYCALC)
# ==========================================
def calcular_longitud(puntos):
    total = 0.0
    for i in range(len(puntos) - 1):
        total += float(np.linalg.norm(np.array(puntos[i + 1]) - np.array(puntos[i])))
    return total

def redondear_manguera(metros):
    for e in [5, 10, 15, 20, 25, 30, 35, 40, 50, 60, 75, 100]:
        if metros <= e:
            return f"{e} m"
    return f"{int(np.ceil(metros / 10.0) * 10)} m (Combinado)"

def generar_ruta_cable(origen, rack_pos, tipo, pick_pos, truss_in, truss_out, seno_pick=1.5):
    """
    Convención ArrayCalc: X = Fondo/Público, Y = Ancho (-L / +R), Z = Altura.
    """
    ox, oy, oz = origen
    rx, ry, rz = rack_pos
    puntos = [(ox, oy, oz)]

    if tipo == "Directo a Suelo (Subs/Front)":
        puntos.extend([
            (ox, oy, 0.0),
            (ox, ry, 0.0),
            (rx, ry, 0.0),
            (rx, ry, rz)
        ])

    elif tipo == "Cable Pick":
        px, py, pz = pick_pos
        mid_x, mid_y = (ox + px) / 2, (oy + py) / 2
        mid_z = max(0.5, min(oz, pz) - seno_pick)
        puntos.extend([
            (mid_x, mid_y, mid_z),
            (px, py, pz),
            (px, py, 0.0),      # Bajada a plomo
            (px, ry, 0.0),      # Suelo en Y
            (rx, ry, 0.0),      # Suelo en X
            (rx, ry, rz)        # Entrada al rack
        ])

    elif tipo == "Truss":
        tix, tiy, tiz = truss_in
        tox, toy, toz = truss_out
        puntos.extend([
            (tix, tiy, tiz),    # Salto al truss
            (tox, toy, toz),    # Recorrido por truss
            (tox, toy, 0.0),    # Bajada por torre/pata
            (tox, ry, 0.0),     # Suelo en Y
            (rx, ry, 0.0),      # Suelo en X
            (rx, ry, rz)
        ])

    elif tipo == "Cable Pick + Truss":
        px, py, pz = pick_pos
        tix, tiy, tiz = truss_in
        tox, toy, toz = truss_out
        mid_x, mid_y = (ox + px) / 2, (oy + py) / 2
        mid_z = max(0.5, min(oz, pz) - seno_pick)
        puntos.extend([
            (mid_x, mid_y, mid_z),
            (px, py, pz),
            (tix, tiy, tiz),
            (tox, toy, toz),
            (tox, toy, 0.0),
            (tox, ry, 0.0),
            (rx, ry, 0.0),
            (rx, ry, rz)
        ])

    return puntos


# ==========================================
# 3. BARRA LATERAL: CARGA DE ARCHIVOS Y ESCENARIO
# ==========================================
with st.sidebar:
    st.header("📂 1. Archivos ArrayCalc")
    archivo_dxf = st.file_uploader("Subir geometría (.dxf)", type=["dxf"])
    archivo_csv = st.file_uploader("Subir PartsList (.csv)", type=["csv"])

    st.markdown("---")
    st.header("🎭 2. Escenario (Referencia)")
    c_w, c_d, c_h = st.columns(3)
    esc_ancho_y = c_w.number_input("Ancho Y (m)", value=16.0, step=1.0)
    esc_fondo_x = c_d.number_input("Fondo X (m)", value=10.0, step=1.0)
    esc_alto_z = c_h.number_input("Alto Z (m)", value=1.2, step=0.2)

    st.markdown("---")
    margen_coca = st.number_input("Margen peinado / coca (m)", value=4.0, step=0.5)
    seno_pick = st.number_input("Seno/comba Cable Pick (m)", value=1.5, step=0.5)

# Procesar DXF o cargar ejemplo
capa_caras = {}
if archivo_dxf is not None:
    texto_dxf = archivo_dxf.getvalue().decode("utf-8", errors="replace")
    capa_caras, df_sistemas = parsear_dxf_arraycalc(texto_dxf)
    st.sidebar.success(f"DXF cargado: {len(capa_caras)} capas 3D.")
else:
    df_sistemas = pd.DataFrame([
        {"Sistema": "CabinetsMainArray_L", "X": 2.0,  "Y": -7.0, "Z": 10.8, "Color": "#1f77b4"},
        {"Sistema": "CabinetsMainArray_R", "X": 2.0,  "Y":  7.0, "Z": 10.8, "Color": "#1f77b4"},
        {"Sistema": "CabinetsSUBArray L",  "X": -1.0, "Y": -8.0, "Z": 0.9,  "Color": "#ff7f0e"},
        {"Sistema": "CabinetsSUBArray R",  "X": -1.0, "Y":  8.0, "Z": 0.9,  "Color": "#ff7f0e"},
    ])

if archivo_csv is not None:
    with st.expander("📦 Material detectado en PartsList CSV", expanded=False):
        st.dataframe(leer_partslist_csv(archivo_csv), use_container_width=True, hide_index=True)

# ==========================================
# 4. POSICIÓN DE AMPRACKS, ETAPAS Y MOVER RÁPIDO
# ==========================================
st.markdown("### 🎛️ 1. Posición de Ampracks y Cantidad de Etapas")

# Detectar etapas totales del CSV si está cargado (D80, D40, D20, D12)
etapas_csv = None
if archivo_csv is not None:
    archivo_csv.seek(0)
    df_parts = leer_partslist_csv(archivo_csv)
    mask_amps = df_parts["Part name"].astype(str).str.upper().str.match(r"^D(80|40|20|12|6)\b")
    etapas_csv = int(df_parts.loc[mask_amps, "Cantidad"].sum())

if "df_racks_ac" not in st.session_state:
    st.session_state.df_racks_ac = pd.DataFrame([
        {"Rack": "Amprack L (Escenario)", "Etapas": 6, "X": -4.0, "Y": -9.5, "Z": 0.0},
        {"Rack": "Amprack R (Escenario)", "Etapas": 6, "X": -4.0, "Y":  9.5, "Z": 0.0},
    ])
if "rack_ver" not in st.session_state:
    st.session_state.rack_ver = 0

col_tbl, col_joy = st.columns([2.2, 1.3])

with col_tbl:
    df_racks_edit = st.data_editor(
        st.session_state.df_racks_ac,
        num_rows="dynamic",
        use_container_width=True,
        key=f"editor_racks_ac_{st.session_state.rack_ver}",
        column_config={
            "Etapas": st.column_config.NumberColumn("Etapas (D80/D40)", min_value=1, max_value=30, step=1),
            "X": st.column_config.NumberColumn("X Fondo (m)", step=0.5, format="%.1f"),
            "Y": st.column_config.NumberColumn("Y Ancho (m)", step=0.5, format="%.1f"),
            "Z": st.column_config.NumberColumn("Z Altura (m)", step=0.5, format="%.1f"),
        }
    )

# Métricas de control de etapas y canales
etapas_ubicadas = int(df_racks_edit["Etapas"].fillna(0).sum())
canales_totales = etapas_ubicadas * 4

m1, m2, m3 = st.columns(3)
m1.metric("Etapas ubicadas", f"{etapas_ubicadas}", delta=(f"{etapas_ubicadas - etapas_csv} vs CSV" if etapas_csv is not None else None))
m2.metric("Canales disponibles (×4)", f"{canales_totales} ch")
m3.metric("Mangueras NL8 máx. (1/etapa)", f"{etapas_ubicadas} NL8")

# Panel de movimiento rápido (Joystick)
with col_joy:
    st.markdown("**🕹️ Mover Rack rápido**")
    lista_racks = df_racks_edit["Rack"].dropna().tolist()
    if lista_racks:
        rack_mover = st.selectbox("Rack a desplazar", lista_racks, label_visibility="collapsed")
        paso = st.radio("Paso (m)", [0.5, 1.0, 2.0], horizontal=True, index=1)

        def desplazar_rack(eje, delta):
            df_tmp = df_racks_edit.copy()
            df_tmp.loc[df_tmp["Rack"] == rack_mover, eje] += delta
            st.session_state.df_racks_ac = df_tmp
            st.session_state.rack_ver += 1
            st.rerun()

        b1, b2 = st.columns(2)
        if b1.button(f"⬅️ Y -{paso}m (L)", use_container_width=True): desplazar_rack("Y", -paso)
        if b2.button(f"➡️ Y +{paso}m (R)", use_container_width=True): desplazar_rack("Y", paso)

        b3, b4 = st.columns(2)
        if b3.button(f"⬆️ X +{paso}m (Boca)", use_container_width=True): desplazar_rack("X", paso)
        if b4.button(f"⬇️ X -{paso}m (Fondo)", use_container_width=True): desplazar_rack("X", -paso)

        b5, b6 = st.columns(2)
        if b5.button(f"🔼 Z +{paso}m (Subir)", use_container_width=True): desplazar_rack("Z", paso)
        if b6.button(f"🔽 Z -{paso}m (Bajar)", use_container_width=True): desplazar_rack("Z", -paso)

racks_dict = {
    row["Rack"]: (float(row["X"]), float(row["Y"]), float(row["Z"]))
    for _, row in df_racks_edit.iterrows() if pd.notna(row["Rack"])
}
nombres_racks = list(racks_dict.keys())

# ==========================================
# 5. CONFIGURACIÓN DE DESEMBARCO POR SISTEMA
# ==========================================
st.markdown("### ⛓️ 2. Rutas de Desembarco por Sistema")
rutas_calculadas = []
resultados_tabla = []

cols_cfg = st.columns(2)
for idx, row in df_sistemas.iterrows():
    sis = row["Sistema"]
    ox, oy, oz = float(row["X"]), float(row["Y"]), float(row["Z"])
    color = row.get("Color", "#1f77b4")

    # Elegir rack por defecto según lado Y (-L / +R)
    lado_def = 0 if oy <= 0 else (1 if len(nombres_racks) > 1 else 0)
    signo_y = -1.0 if oy <= 0 else 1.0
    es_suelo = oz < 3.0
    opciones_tipo = ["Cable Pick", "Truss", "Cable Pick + Truss", "Directo a Suelo (Subs/Front)"]
    idx_tipo_def = 3 if es_suelo else 0

    with cols_cfg[idx % 2].expander(f"🔊 {sis}  (X:{ox} | Y:{oy} | Z:{oz} m)", expanded=(idx < 2)):
        c1, c2 = st.columns(2)
        rack_sel = c1.selectbox("Rack Destino", nombres_racks, index=lado_def, key=f"rk_{idx}")
        tipo_des = c2.selectbox("Tipo de Desembarco", opciones_tipo, index=idx_tipo_def, key=f"tp_{idx}")

        pick_pos = (ox - 2.0, oy, max(0.5, oz - 0.5))
        truss_in = (ox - 2.0, oy, oz + 0.5)
        truss_out = (ox - 2.0, signo_y * (esc_ancho_y / 2 + 1.0), oz + 0.5)

        if "Cable Pick" in tipo_des:
            st.caption("📍 Motor Cable Pick (X fondo, Y ancho, Z altura)")
            p1, p2, p3 = st.columns(3)
            px = p1.number_input("Pick X", value=float(ox - 2.0), step=0.5, key=f"px_{idx}")
            py = p2.number_input("Pick Y", value=float(oy), step=0.5, key=f"py_{idx}")
            pz = p3.number_input("Pick Z", value=float(max(0.5, oz - 0.5)), step=0.5, key=f"pz_{idx}")
            pick_pos = (px, py, pz)

        if "Truss" in tipo_des:
            st.caption("🏗️ Tramo de Truss (Entrada → Bajada lateral/trasera)")
            t1, t2, t3 = st.columns(3)
            tix = t1.number_input("Truss In X", value=float(ox - 2.0), step=0.5, key=f"tix_{idx}")
            tiy = t2.number_input("Truss In Y", value=float(oy), step=0.5, key=f"tiy_{idx}")
            tz  = t3.number_input("Truss Z", value=float(oz + 0.5), step=0.5, key=f"tz_{idx}")
            t4, t5 = st.columns(2)
            tox = t4.number_input("Bajada X", value=float(ox - 2.0), step=0.5, key=f"tox_{idx}")
            toy = t5.number_input("Bajada Y", value=float(signo_y * (esc_ancho_y / 2 + 1.0)), step=0.5, key=f"toy_{idx}")
            truss_in = (tix, tiy, tz)
            truss_out = (tox, toy, tz)

        puntos = generar_ruta_cable(
            (ox, oy, oz), racks_dict[rack_sel], tipo_des,
            pick_pos, truss_in, truss_out, seno_pick=seno_pick
        )
        long_geom = calcular_longitud(puntos)
        long_total = long_geom + margen_coca

        rutas_calculadas.append({
            "sistema": sis, "puntos": puntos, "color": color,
            "pick": pick_pos if "Cable Pick" in tipo_des else None,
            "truss": (truss_in, truss_out) if "Truss" in tipo_des else None,
            "total": long_total
        })
        resultados_tabla.append({
            "Sistema": sis,
            "Rack Destino": rack_sel,
            "Desembarco": tipo_des,
            "Recorrido 3D (m)": round(long_geom, 1),
            "Margen Coca (m)": margen_coca,
            "Total (m)": round(long_total, 1),
            "Tiro a Cargar": redondear_manguera(long_total)
        })

# ==========================================
# 6. VISUALIZADOR 3D CON MALLAS REALES DXF
# ==========================================
st.markdown("### 🌐 3. Vista 3D del Recinto y Cableado")
fig = go.Figure()

# A) Escenario de referencia (X de -esc_fondo_x a 0, Y de -ancho/2 a +ancho/2)
hy = esc_ancho_y / 2
fig.add_trace(go.Mesh3d(
    x=[0, 0, -esc_fondo_x, -esc_fondo_x, 0, 0, -esc_fondo_x, -esc_fondo_x],
    y=[-hy, hy, hy, -hy, -hy, hy, hy, -hy],
    z=[0, 0, 0, 0, esc_alto_z, esc_alto_z, esc_alto_z, esc_alto_z],
    i=[7, 0, 0, 0, 4, 4, 6, 6, 4, 0, 3, 2],
    j=[3, 4, 1, 2, 5, 6, 5, 2, 0, 1, 6, 3],
    k=[0, 7, 2, 3, 6, 7, 1, 1, 5, 5, 7, 6],
    color="lightgray", opacity=0.3, name="Escenario", hoverinfo="name"
))

# B) Dibujar geometría 3D real del DXF (cajas y bumpers con aristas)
modo_cajas = st.radio(
    "Estilo de dibujo de cajas (DXF):",
    ["Sólido + Aristas", "Solo Aristas (CAD)", "Solo Sólido"],
    horizontal=True
)

colores_malla = {
    "Frames": "#222222",
    "MainArray": "#1f77b4",
    "SUB": "#ff7f0e",
    "PointSource": "#2ca02c"
}

for capa, caras in capa_caras.items():
    vx, vy, vz, ti, tj, tk = [], [], [], [], [], []
    ex, ey, ez = [], [], []  # Coordenadas para dibujar las aristas (contorno)
    offset = 0

    for pts in caras:
        for p in pts:
            vx.append(p[0]); vy.append(p[1]); vz.append(p[2])
        if len(pts) == 3:
            ti.append(offset); tj.append(offset + 1); tk.append(offset + 2)
        elif len(pts) >= 4:
            ti.extend([offset, offset])
            tj.extend([offset + 1, offset + 2])
            tk.extend([offset + 2, offset + 3])
        offset += len(pts)

        # Cerrar el perímetro de cada cara para las aristas
        for p in pts + [pts[0]]:
            ex.append(p[0]); ey.append(p[1]); ez.append(p[2])
        ex.append(None); ey.append(None); ez.append(None)

    c_malla = "#7f7f7f"
    for k, col in colores_malla.items():
        if k.lower() in capa.lower():
            c_malla = col
            break

    # 1. Malla sólida con sombreado plano por cara
    if modo_cajas in ("Sólido + Aristas", "Solo Sólido"):
        fig.add_trace(go.Mesh3d(
            x=vx, y=vy, z=vz, i=ti, j=tj, k=tk,
            color=c_malla,
            opacity=0.9,
            flatshading=True,
            lighting=dict(ambient=0.55, diffuse=0.85, roughness=0.6, specular=0.2),
            name=f"DXF: {capa}",
            hoverinfo="name"
        ))

    # 2. Contorno de aristas de cada caja
    if modo_cajas in ("Sólido + Aristas", "Solo Aristas (CAD)"):
        fig.add_trace(go.Scatter3d(
            x=ex, y=ey, z=ez,
            mode="lines",
            line=dict(color="#111111" if modo_cajas == "Sólido + Aristas" else c_malla, width=1.5),
            name=f"Aristas: {capa}",
            showlegend=(modo_cajas == "Solo Aristas (CAD)"),
            hoverinfo="skip"
        ))

# C) Ampracks en 3D con volumen proporcional al nº de etapas (3 etapas = 1 touring rack ~0.6x0.8x1.0m)
for _, r_row in df_racks_edit.iterrows():
    if pd.isna(r_row["Rack"]):
        continue
    rx, ry, rz = float(r_row["X"]), float(r_row["Y"]), float(r_row["Z"])
    n_etapas = max(1, int(r_row.get("Etapas", 3)))
    n_racks_fisicos = int(np.ceil(n_etapas / 3.0))  # Touring racks de 3x D80
    dx, dy, dz = 0.8, 0.65 * n_racks_fisicos, 1.05

    fig.add_trace(go.Mesh3d(
        x=[rx-dx/2, rx+dx/2, rx+dx/2, rx-dx/2, rx-dx/2, rx+dx/2, rx+dx/2, rx-dx/2],
        y=[ry-dy/2, ry-dy/2, ry+dy/2, ry+dy/2, ry-dy/2, ry-dy/2, ry+dy/2, ry+dy/2],
        z=[rz, rz, rz, rz, rz+dz, rz+dz, rz+dz, rz+dz],
        i=[7, 0, 0, 0, 4, 4, 6, 6, 4, 0, 3, 2],
        j=[3, 4, 1, 2, 5, 6, 5, 2, 0, 1, 6, 3],
        k=[0, 7, 2, 3, 6, 7, 1, 1, 5, 5, 7, 6],
        color="#d62728", opacity=0.85, flatshading=True,
        name=f"{r_row['Rack']} ({n_etapas} etapas)",
        hovertemplate=f"<b>{r_row['Rack']}</b><br>Etapas: {n_etapas} ({n_etapas*4} ch)<br>Racks físicos: {n_racks_fisicos}<extra></extra>"
    ))
    fig.add_trace(go.Scatter3d(
        x=[rx], y=[ry], z=[rz + dz + 0.3],
        mode="text",
        text=[f"{r_row['Rack']} ({n_etapas}x)"],
        showlegend=False, hoverinfo="skip"
    ))

# D) Rutas de cable, Picks y Trusses
for r in rutas_calculadas:
    xs, ys, zs = zip(*r["puntos"])
    fig.add_trace(go.Scatter3d(
        x=xs, y=ys, z=zs, mode="lines+markers",
        line=dict(color=r["color"], width=5),
        marker=dict(size=3, color=r["color"]),
        name=f"Cable {r['sistema']} ({r['total']:.1f}m)",
        hovertemplate=f"<b>{r['sistema']}</b><br>X:%{{x:.1f}}m Y:%{{y:.1f}}m Z:%{{z:.1f}}m<extra></extra>"
    ))
    if r["pick"]:
        fig.add_trace(go.Scatter3d(
            x=[r["pick"][0]], y=[r["pick"][1]], z=[r["pick"][2]],
            mode="markers",
            marker=dict(size=6, symbol="diamond", color="#f1c40f", line=dict(color="black", width=1)),
            showlegend=False, hovertemplate=f"<b>Cable Pick ({r['sistema']})</b><extra></extra>"
        ))
    if r["truss"]:
        tin, tout = r["truss"]
        fig.add_trace(go.Scatter3d(
            x=[tin[0], tout[0]], y=[tin[1], tout[1]], z=[tin[2], tout[2]],
            mode="lines", line=dict(color="#555555", width=9),
            showlegend=False, hovertemplate="<b>Tramo Truss</b><extra></extra>"
        ))

fig.update_layout(
    scene=dict(
        xaxis_title="X - Fondo / Público (m)",
        yaxis_title="Y - Ancho L(-) / R(+) (m)",
        zaxis_title="Z - Altura (m)",
        aspectmode="data",
        camera=dict(eye=dict(x=1.5, y=1.3, z=0.8))
    ),
    margin=dict(l=0, r=0, b=0, t=10),
    height=680
)
st.plotly_chart(fig, use_container_width=True)

# ==========================================
# 7. RESUMEN DE METROS Y CARGA
# ==========================================
st.markdown("### 📋 4. Resumen de Tiradas Calculadas")
st.dataframe(pd.DataFrame(resultados_tabla), use_container_width=True, hide_index=True)