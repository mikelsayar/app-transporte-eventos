import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go

st.set_page_config(page_title="Diseño Cableado 3D", page_icon="📐", layout="wide")
st.title("📐 Visualizador 3D y Rutas de Desembarco")

# --- FUNCIONES DE CÁLCULO GEOMÉTRICO ---
def calcular_longitud_ruta(puntos):
    """Calcula la distancia total en metros de una polilínea 3D [(x,y,z), ...]"""
    total = 0.0
    for i in range(len(puntos) - 1):
        p1 = np.array(puntos[i], dtype=float)
        p2 = np.array(puntos[i + 1], dtype=float)
        total += np.linalg.norm(p2 - p1)
    return total

def redondear_manguera(metros):
    """Sugiere el tiro estándar de almacén inmediatamente superior"""
    estandares = [5, 10, 15, 20, 25, 30, 35, 40, 50, 60, 75, 100]
    for e in estandares:
        if metros <= e:
            return f"{e} m"
    return f"{int(np.ceil(metros / 10.0) * 10)} m (Combinado)"

def generar_ruta_cable(origen, rack_pos, tipo, pick_pos, truss_in, truss_out, seno_pick=1.5):
    """
    Construye los puntos 3D (waypoints) del cable y devuelve (puntos, metros_extra_seno).
    Convención de ejes: X = Ancho (L negativo, R positivo), Y = Fondo (0 boca, - atrás, + público), Z = Altura.
    """
    ox, oy, oz = origen
    rx, ry, rz = rack_pos
    puntos = [(ox, oy, oz)]
    extra_seno = 0.0

    if tipo == "Cable Pick":
        px, py, pz = pick_pos
        # Punto intermedio más bajo para simular la comba/seno entre array y pick
        mid_x, mid_y = (ox + px) / 2, (oy + py) / 2
        mid_z = min(oz, pz) - seno_pick
        puntos.extend([
            (mid_x, mid_y, max(0.5, mid_z)),
            (px, py, pz),
            (px, py, 0.0),          # Bajada a plomo al suelo
            (rx, py, 0.0),          # Recorrido ortogonal en X por suelo
            (rx, ry, 0.0),          # Recorrido ortogonal en Y por suelo
            (rx, ry, rz)            # Entrada al rack
        ])

    elif tipo == "Truss":
        tix, tiy, tiz = truss_in
        tox, toy, toz = truss_out
        puntos.extend([
            (tix, tiy, tiz),        # Salto al truss
            (tox, toy, toz),        # Recorrido por el truss
            (tox, toy, 0.0),        # Bajada por torre/pata
            (rx, toy, 0.0),         # Suelo X
            (rx, ry, 0.0),          # Suelo Y
            (rx, ry, rz)            # Rack
        ])

    elif tipo == "Cable Pick + Truss":
        px, py, pz = pick_pos
        tix, tiy, tiz = truss_in
        tox, toy, toz = truss_out
        mid_x, mid_y = (ox + px) / 2, (oy + py) / 2
        mid_z = min(oz, pz) - seno_pick
        puntos.extend([
            (mid_x, mid_y, max(0.5, mid_z)),
            (px, py, pz),           # Motor Cable Pick
            (tix, tiy, tiz),        # Entrada al truss desde el pick
            (tox, toy, toz),        # Recorrido horizontal por truss
            (tox, toy, 0.0),        # Bajada a suelo
            (rx, toy, 0.0),         # Suelo X
            (rx, ry, 0.0),          # Suelo Y
            (rx, ry, rz)            # Rack
        ])

    return puntos

# --- 1. IMPORTACIÓN CSV O DATOS DE EJEMPLO ---
with st.sidebar:
    st.header("1. Escenario y Sistema")
    archivo_csv = st.file_uploader("Importar CSV de posiciones (X, Y, Z)", type=["csv"])
    
    st.markdown("**Dimensiones Escenario (m)**")
    c_w, c_d, c_h = st.columns(3)
    esc_ancho = c_w.number_input("Ancho X", value=16.0, step=1.0)
    esc_fondo = c_d.number_input("Fondo Y", value=12.0, step=1.0)
    esc_alto = c_h.number_input("Alto Z", value=1.5, step=0.5)
    
    st.markdown("---")
    margen_coca = st.number_input("Margen peinado / coca (m)", value=4.0, step=0.5)
    seno_pick = st.number_input("Comba/Seno en Cable Pick (m)", value=1.5, step=0.5)

# Datos por defecto si no se sube CSV
if archivo_csv is not None:
    df_sistemas = pd.read_csv(archivo_csv)
    st.sidebar.success("CSV cargado correctamente.")
else:
    df_sistemas = pd.DataFrame([
        {"Sistema": "PA Main L (KSL)",   "X": -7.5, "Y": 0.0,  "Z": 10.5, "Color": "#1f77b4"},
        {"Sistema": "PA Main R (KSL)",   "X":  7.5, "Y": 0.0,  "Z": 10.5, "Color": "#1f77b4"},
        {"Sistema": "Fly Sub L (SL)",    "X": -6.0, "Y": -1.0, "Z": 10.0, "Color": "#ff7f0e"},
        {"Sistema": "Fly Sub R (SL)",    "X":  6.0, "Y": -1.0, "Z": 10.0, "Color": "#ff7f0e"},
        {"Sistema": "Outfill L (XSL)",   "X": -9.5, "Y": -1.5, "Z": 9.5,  "Color": "#2ca02c"},
        {"Sistema": "Outfill R (XSL)",   "X":  9.5, "Y": -1.5, "Z": 9.5,  "Color": "#2ca02c"},
    ])

# --- 2. POSICIÓN DE AMPRACKS ---
st.markdown("### 🎛️ 1. Posición de Ampracks (Editable)")
if "df_racks" not in st.session_state:
    st.session_state.df_racks = pd.DataFrame([
        {"Rack": "Amprack L (Escenario)", "X": -10.0, "Y": -6.0, "Z": 0.5},
        {"Rack": "Amprack R (Escenario)", "X":  10.0, "Y": -6.0, "Z": 0.5},
    ])

df_racks_edit = st.data_editor(
    st.session_state.df_racks,
    num_rows="dynamic",
    use_container_width=True,
    key="editor_racks"
)
racks_dict = {row["Rack"]: (row["X"], row["Y"], row["Z"]) for _, row in df_racks_edit.iterrows() if pd.notna(row["Rack"])}
nombres_racks = list(racks_dict.keys())

# --- 3. CONFIGURACIÓN DE DESEMBARCOS POR SISTEMA ---
st.markdown("### ⛓️ 2. Configuración de Desembarco por Sistema")

rutas_calculadas = []
resultados_tabla = []

cols_cfg = st.columns(2)
for idx, row in df_sistemas.iterrows():
    sis = row["Sistema"]
    ox, oy, oz = float(row["X"]), float(row["Y"]), float(row["Z"])
    color = row.get("Color", "#1f77b4")
    lado_def = 0 if ox <= 0 else (1 if len(nombres_racks) > 1 else 0)
    signo = -1.0 if ox <= 0 else 1.0

    with cols_cfg[idx % 2].expander(f"🔊 {sis}  ({ox}, {oy}, {oz}m)", expanded=(idx < 2)):
        c1, c2 = st.columns(2)
        rack_sel = c1.selectbox("Rack Destino", nombres_racks, index=lado_def, key=f"rack_{idx}")
        tipo_des = c2.selectbox("Tipo de Desembarco", ["Cable Pick", "Truss", "Cable Pick + Truss"], key=f"tipo_{idx}")

        pick_pos = (ox, oy - 2.0, oz - 1.0)
        truss_in = (ox, oy - 1.5, oz + 1.0)
        truss_out = (signo * (esc_ancho / 2 + 1.0), oy - 1.5, oz + 1.0)

        if "Cable Pick" in tipo_des:
            st.caption("📍 Coordenadas Motor Cable Pick (X, Y, Z)")
            p1, p2, p3 = st.columns(3)
            px = p1.number_input("Pick X", value=float(ox), step=0.5, key=f"px_{idx}")
            py = p2.number_input("Pick Y", value=float(oy - 2.0), step=0.5, key=f"py_{idx}")
            pz = p3.number_input("Pick Z", value=float(oz - 0.5), step=0.5, key=f"pz_{idx}")
            pick_pos = (px, py, pz)

        if "Truss" in tipo_des:
            st.caption("🏗️ Tramo de Truss (Entrada → Bajada)")
            t1, t2, t3 = st.columns(3)
            tix = t1.number_input("Truss In X", value=float(ox), step=0.5, key=f"tix_{idx}")
            tiy = t2.number_input("Truss In Y", value=float(oy - 2.0), step=0.5, key=f"tiy_{idx}")
            tz  = t3.number_input("Altura Truss Z", value=float(oz + 1.0), step=0.5, key=f"tz_{idx}")
            
            t4, t5 = st.columns(2)
            tox = t4.number_input("Bajada Truss X", value=float(signo * (esc_ancho / 2 + 1.0)), step=0.5, key=f"tox_{idx}")
            toy = t5.number_input("Bajada Truss Y", value=float(oy - 2.0), step=0.5, key=f"toy_{idx}")
            truss_in = (tix, tiy, tz)
            truss_out = (tox, toy, tz)

        # Generar trazado 3D y calcular metros
        puntos = generar_ruta_cable(
            (ox, oy, oz), racks_dict[rack_sel], tipo_des,
            pick_pos, truss_in, truss_out, seno_pick=seno_pick
        )
        long_geom = calcular_longitud_ruta(puntos)
        long_total = long_geom + margen_coca

        rutas_calculadas.append({
            "sistema": sis, "puntos": puntos, "color": color,
            "tipo": tipo_des, "pick": pick_pos if "Cable Pick" in tipo_des else None,
            "truss": (truss_in, truss_out) if "Truss" in tipo_des else None,
            "total": long_total
        })
        resultados_tabla.append({
            "Sistema": sis,
            "Rack Destino": rack_sel,
            "Desembarco": tipo_des,
            "Recorrido Real (m)": round(long_geom, 1),
            "Margen Coca (m)": margen_coca,
            "Total Necesario (m)": round(long_total, 1),
            "Tiro a Cargar": redondear_manguera(long_total)
        })

# --- 4. VISUALIZADOR 3D INTERACTIVO (PLOTLY) ---
st.markdown("### 🌐 3. Vista 3D del Trazado de Cableado")
fig = go.Figure()

# A) Dibujar Escenario (caja semitransparente)
hw = esc_ancho / 2
fig.add_trace(go.Mesh3d(
    x=[-hw, hw, hw, -hw, -hw, hw, hw, -hw],
    y=[0, 0, -esc_fondo, -esc_fondo, 0, 0, -esc_fondo, -esc_fondo],
    z=[0, 0, 0, 0, esc_alto, esc_alto, esc_alto, esc_alto],
    i=[7, 0, 0, 0, 4, 4, 6, 6, 4, 0, 3, 2],
    j=[3, 4, 1, 2, 5, 6, 5, 2, 0, 1, 6, 3],
    k=[0, 7, 2, 3, 6, 7, 1, 1, 5, 5, 7, 6],
    color="lightgray", opacity=0.35, name="Escenario", hoverinfo="name"
))

# B) Dibujar Ampracks
fig.add_trace(go.Scatter3d(
    x=df_racks_edit["X"], y=df_racks_edit["Y"], z=df_racks_edit["Z"],
    mode="markers+text",
    marker=dict(size=9, symbol="square", color="#d62728"),
    text=df_racks_edit["Rack"], textposition="top center",
    name="Ampracks"
))

# C) Dibujar Sistemas, Picks, Trusses y Rutas de Cable
for r in rutas_calculadas:
    xs, ys, zs = zip(*r["puntos"])
    
    # Línea del mazo de cableado
    fig.add_trace(go.Scatter3d(
        x=xs, y=ys, z=zs,
        mode="lines+markers",
        line=dict(color=r["color"], width=5),
        marker=dict(size=3, color=r["color"]),
        name=f"{r['sistema']} ({r['total']:.1f}m)",
        hovertemplate=f"<b>{r['sistema']}</b><br>X: %{{x}}m | Y: %{{y}}m | Z: %{{z}}m<extra></extra>"
    ))
    
    # Marcador de origen (Array)
    fig.add_trace(go.Scatter3d(
        x=[xs[0]], y=[ys[0]], z=[zs[0]],
        mode="markers+text",
        marker=dict(size=7, color=r["color"], symbol="circle"),
        text=[r["sistema"]], textposition="top center",
        showlegend=False
    ))

    # Marcador de Cable Pick (Rombo amarillo)
    if r["pick"]:
        fig.add_trace(go.Scatter3d(
            x=[r["pick"][0]], y=[r["pick"][1]], z=[r["pick"][2]],
            mode="markers",
            marker=dict(size=6, symbol="diamond", color="#f1c40f", line=dict(color="black", width=1)),
            name=f"Pick {r['sistema']}", showlegend=False,
            hovertemplate=f"<b>Cable Pick ({r['sistema']})</b><br>X:%{{x}} Y:%{{y}} Z:%{{z}}<extra></extra>"
        ))

    # Línea de Truss (Gris grueso)
    if r["truss"]:
        tin, tout = r["truss"]
        fig.add_trace(go.Scatter3d(
            x=[tin[0], tout[0]], y=[tin[1], tout[1]], z=[tin[2], tout[2]],
            mode="lines",
            line=dict(color="#555555", width=9),
            name=f"Truss {r['sistema']}", showlegend=False,
            hovertemplate="<b>Tramo Truss</b><extra></extra>"
        ))

fig.update_layout(
    scene=dict(
        xaxis_title="X - Ancho (m)",
        yaxis_title="Y - Fondo / Público (m)",
        zaxis_title="Z - Altura (m)",
        aspectmode="data",
        camera=dict(eye=dict(x=1.4, y=1.6, z=0.9))
    ),
    margin=dict(l=0, r=0, b=0, t=10),
    height=650
)

st.plotly_chart(fig, use_container_width=True)

# --- 5. RESUMEN DE METROS Y CARGA ---
st.markdown("### 📋 4. Resumen de Tiradas Calculadas")
st.dataframe(pd.DataFrame(resultados_tabla), use_container_width=True, hide_index=True)