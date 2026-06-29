import streamlit as st
import geopandas as gpd
import folium
from folium.plugins import Draw
from streamlit_folium import st_folium
from shapely.geometry import Polygon, shape
import numpy as np
import json
import pandas as pd

# ==========================================
# CONFIGURATION DE LA PAGE
# ==========================================
st.set_page_config(page_title="Analyseur Cadastral MVP", layout="wide")
st.title("🗺️ Plateforme de Gestion Cadastrale (MVP)")
st.write("Chargez, visualisez et testez les chevauchements de parcelles en temps réel.")
st.caption(
    "Données : extrait du cadastre de l'Eurométropole de Strasbourg "
    "(open data Etalab, licence ouverte v2) — zone de Mittelhausbergen."
)

DATA_PATH = "data/parcelles_cadastrales_zone.geojson"


# ==========================================
# 1. COUCHE DONNÉES : Chargement & Préparation
# ==========================================
@st.cache_data
def load_cadastre(filepath: str = DATA_PATH):
    """Charge le GeoJSON cadastral, harmonise le CRS et simule le statut foncier."""
    try:
        gdf = gpd.read_file(filepath)

        # Sécurité : conversion de toutes les colonnes non géométriques en chaînes
        # (évite l'erreur "Timestamp is not JSON serializable" dans Folium)
        for col in gdf.columns:
            if col == "geometry":
                continue
            if gdf[col].dtype == "datetime64[ns]" or col.endswith("_date") or col.endswith("_at"):
                gdf[col] = gdf[col].astype(str)
            elif gdf[col].dtype == object:
                gdf[col] = gdf[col].astype(str)

        # Harmonisation du système de coordonnées en EPSG:4326 (GPS)
        if gdf.crs is None or gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs(epsg=4326)

        # Simulation d'un statut "libre" / "occupé" si absent
        if "statut" not in gdf.columns:
            rng = np.random.RandomState(42)
            gdf["statut"] = rng.choice(["libre", "occupe"], size=len(gdf), p=[0.6, 0.4])

        # Ajout d'un ID séquentiel lisible si absent
        if "id" not in gdf.columns:
            gdf["id"] = gdf.index + 1

        return gdf
    except Exception as e:
        st.error(f"Erreur lors du chargement du fichier '{filepath}' : {e}")
        return None


gdf_cadastre = load_cadastre()


# ==========================================
# 2. COUCHE LOGIQUE MÉTIER : Moteur Géométrique
# ==========================================
def check_parcel(new_parcel_geom, gdf, seuil_occupe: float = 99.5):
    """Calcule le taux d'empiètement d'une nouvelle parcelle sur le cadastre existant.

    Retourne un dict :
        statut_global      : "Libre" / "Chevauchement Partiel" / "Occupé"
        pourcentage_total  : float, % de la nouvelle parcelle recouvert au total
        details            : liste des parcelles existantes en conflit, triée
                             par empiètement décroissant
        intersection_geoms : liste de géométries Shapely (en EPSG:4326) représentant
                             les zones de chevauchement avec une parcelle OCCUPÉE
                             uniquement (pour affichage en orange) ; les chevauchements
                             avec une parcelle libre sont comptés dans le pourcentage
                             global mais n'apparaissent pas dans cette liste.
    """
    if gdf is None or gdf.empty:
        return {"statut_global": "Erreur", "pourcentage_total": 0, "details": [], "intersection_geoms": []}

    # Détection dynamique de la zone UTM locale pour des calculs en m² précis
    centroid = gdf.geometry.union_all().centroid
    utm_zone = int((centroid.x + 180) / 6) + 1
    epsg_utm = 32600 + utm_zone if centroid.y >= 0 else 32700 + utm_zone

    # Projection métrique temporaire
    gdf_metric = gdf.to_crs(epsg=epsg_utm)
    new_geom_metric = gpd.GeoSeries([new_parcel_geom], crs="EPSG:4326").to_crs(epsg=epsg_utm).iloc[0]

    new_area = new_geom_metric.area
    if new_area == 0:
        return {"statut_global": "Surface nulle", "pourcentage_total": 0, "details": [], "intersection_geoms": []}

    intersections_details = []
    intersection_geoms_metric = []  # uniquement les zones en conflit avec une parcelle OCCUPÉE
    total_intersection_area = 0.0

    for idx, row in gdf_metric.iterrows():
        if not new_geom_metric.intersects(row["geometry"]):
            continue

        intersect_geom = new_geom_metric.intersection(row["geometry"])
        intersect_area = intersect_geom.area
        if intersect_area <= 0:
            # Contact ponctuel (bord ou coin qui se touche) : aire nulle, pas un vrai conflit
            continue

        statut_parcelle = str(gdf.loc[idx, "statut"]).lower()
        overlap_pct = (intersect_area / new_area) * 100
        intersections_details.append({
            "ID Parcelle": int(gdf.loc[idx, "id"]),
            "Référence cadastrale": gdf.loc[idx, "id_parcellaire"] if "id_parcellaire" in gdf.columns else "",
            "Statut Foncier": statut_parcelle.upper(),
            "Empiètement (%)": round(overlap_pct, 2),
        })
        total_intersection_area += intersect_area

        # On ne garde la géométrie pour l'affichage orange que si la parcelle est OCCUPÉE
        if statut_parcelle == "occupe":
            intersection_geoms_metric.append(intersect_geom)

    total_overlap_pct = round((total_intersection_area / new_area) * 100, 2)
    total_overlap_pct = min(total_overlap_pct, 100.0)

    if total_overlap_pct == 0:
        global_status = "Libre ✅"
    elif total_overlap_pct >= seuil_occupe:
        global_status = "Occupé (Intersection Totale) ❌"
    else:
        global_status = "Chevauchement Partiel ⚠️"

    intersections_details.sort(key=lambda d: d["Empiètement (%)"], reverse=True)

    # Reprojection des zones de conflit en EPSG:4326 pour l'affichage sur la carte
    intersection_geoms_wgs84 = []
    if intersection_geoms_metric:
        intersection_geoms_wgs84 = list(
            gpd.GeoSeries(intersection_geoms_metric, crs=f"EPSG:{epsg_utm}").to_crs(epsg=4326)
        )

    return {
        "statut_global": global_status,
        "pourcentage_total": total_overlap_pct,
        "details": intersections_details,
        "intersection_geoms": intersection_geoms_wgs84,
    }


# ==========================================
# 2bis. CARTOGRAPHIE : fonctions réutilisables
# ==========================================
def build_base_map(gdf, zoom_start: int = 17):
    """Carte Folium centrée sur l'emprise du cadastre, avec le cadastre existant affiché."""
    bounds = gdf.total_bounds
    mean_lat = (bounds[1] + bounds[3]) / 2
    mean_lon = (bounds[0] + bounds[2]) / 2

    m = folium.Map(location=[mean_lat, mean_lon], zoom_start=zoom_start, tiles="OpenStreetMap")

    cols = [c for c in ["id", "id_parcellaire", "statut"] if c in gdf.columns] + ["geometry"]
    gdf_display = gdf[cols].copy()

    folium.GeoJson(
        gdf_display,
        style_function=lambda f: {
            "fillColor": "red" if f["properties"]["statut"] == "occupe" else "green",
            "color": "black",
            "weight": 1,
            "fillOpacity": 0.4,
        },
        tooltip=folium.GeoJsonTooltip(
            fields=[c for c in ["id", "id_parcellaire", "statut"] if c in gdf.columns],
            aliases=["ID Parcelle :", "Référence cadastrale :", "Statut :"][: len(cols) - 1],
        ),
    ).add_to(m)

    return m


def add_new_parcel_layer(m, new_geom, resultat):
    """Ajoute la nouvelle parcelle testée à la carte :
    - contour BLEU (la parcelle entière, intérieur transparent)
    - zones ORANGE pour les portions qui chevauchent réellement une parcelle existante
    """
    # Contour bleu de la nouvelle parcelle, sans remplissage opaque
    folium.GeoJson(
        new_geom,
        style_function=lambda f: {
            "fillColor": "blue",
            "color": "blue",
            "weight": 3,
            "fillOpacity": 0.08,
        },
        tooltip=f"Nouvelle parcelle — {resultat['statut_global']} ({resultat['pourcentage_total']}%)",
    ).add_to(m)

    # Zones de conflit réelles, en orange, par-dessus le contour bleu
    for i, conflict_geom in enumerate(resultat.get("intersection_geoms", [])):
        folium.GeoJson(
            conflict_geom,
            style_function=lambda f: {
                "fillColor": "orange",
                "color": "orange",
                "weight": 2,
                "fillOpacity": 0.65,
            },
            tooltip="Zone en conflit (occupée)",
        ).add_to(m)

    return m


def render_diagnostic(res: dict):
    """Affiche le bloc de diagnostic standard (métriques + tableau de conflits)."""
    st.metric(label="Résultat de la vérification", value=res["statut_global"])
    st.write(f"Taux d'occupation global : **{res['pourcentage_total']}%**")
    st.progress(min(res["pourcentage_total"] / 100, 1.0))

    if res["details"]:
        st.write("### Conflits détectés :")
        st.dataframe(pd.DataFrame(res["details"]), use_container_width=True)
    else:
        st.success("Aucun conflit détecté — le terrain est entièrement libre de droits.")


# ==========================================
# 3. COUCHE PRÉSENTATION : Interface Utilisateur (UI)
# ==========================================
if gdf_cadastre is not None:

    with st.sidebar:
        st.header("ℹ️ À propos des données")
        st.write(f"**{len(gdf_cadastre)}** parcelles chargées.")
        st.write(
            f"- 🟢 Libres : {int((gdf_cadastre['statut'] == 'libre').sum())}\n"
            f"- 🔴 Occupées : {int((gdf_cadastre['statut'] == 'occupe').sum())}"
        )
        if "nom_com" in gdf_cadastre.columns:
            st.write(f"Commune : **{gdf_cadastre['nom_com'].iloc[0]}**")
        st.divider()
        st.caption("🟢 Libre · 🔴 Occupé · 🔵 Contour = nouvelle parcelle · 🟠 Zone en conflit")

    tab_carte, tab_simulation_manuelle = st.tabs(
        ["🗺️ Mode Dessin Interactif", "🧪 Mode Test par Coordonnées"]
    )

    # --- ONGLET 1 : DESSIN INTERACTIF ---
    with tab_carte:
        col1, col2 = st.columns([2, 1])

        with col1:
            st.subheader("Tracez votre parcelle à l'aide de l'outil à gauche")

            m = build_base_map(gdf_cadastre)

            Draw(
                export=False,
                draw_options={
                    "polyline": False, "circle": False, "marker": False, "circlemarker": False,
                    "polygon": True, "rectangle": True,
                },
            ).add_to(m)

            map_output = st_folium(m, width="100%", height=550, key="cadastre_map")

        with col2:
            st.subheader("⚡ Diagnostic en Temps Réel")

            if map_output and map_output.get("last_active_drawing"):
                geom_type = map_output["last_active_drawing"]["geometry"]["type"]

                if geom_type in ["Polygon", "MultiPolygon"]:
                    user_geom = shape(map_output["last_active_drawing"]["geometry"])

                    res = check_parcel(user_geom, gdf_cadastre)
                    render_diagnostic(res)

                    st.write("### Localisation de la nouvelle parcelle")
                    m_result = build_base_map(gdf_cadastre)
                    add_new_parcel_layer(m_result, user_geom, res)
                    st_folium(m_result, width="100%", height=350, key="result_map_draw")
                else:
                    st.warning("Veuillez utiliser uniquement les outils de surface (Polygone ou Rectangle).")
            else:
                st.info("Utilisez l'outil de dessin sur la carte pour tracer une nouvelle parcelle et lancer l'analyse automatique.")

    # --- ONGLET 2 : INTERFACE DE TEST MANUELLE ---
    with tab_simulation_manuelle:
        st.subheader("🧪 Injecter des coordonnées personnalisées pour tester")
        st.write("Entrez une liste de coordonnées GPS (Longitude, Latitude) pour forcer le test d'une géométrie précise.")

        bounds = gdf_cadastre.total_bounds
        c_lon, c_lat = (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
        d = 0.0005

        default_coords = (
            f"[[{c_lon - d}, {c_lat - d}], [{c_lon + d}, {c_lat - d}], "
            f"[{c_lon + d}, {c_lat + d}], [{c_lon - d}, {c_lat + d}]]"
        )

        coord_input = st.text_area(
            "Coordonnées au format JSON (Liste de points [Long, Lat]) :",
            value=default_coords,
            help="Le système fermera automatiquement le polygone lors de la validation.",
        )

        if st.button("Lancer le test de simulation"):
            try:
                parsed_coords = json.loads(coord_input)
                simulated_poly = Polygon(parsed_coords)
                res_sim = check_parcel(simulated_poly, gdf_cadastre)

                # On stocke le résultat en session_state : st_folium déclenche un rerun
                # à chaque interaction, ce qui remettrait st.button(...) à False et
                # ferait disparaître l'affichage si on ne le rendait que dans ce bloc.
                st.session_state["res_sim"] = res_sim
                st.session_state["simulated_poly"] = simulated_poly
            except Exception as error:
                st.session_state["res_sim"] = None
                st.session_state["simulated_poly"] = None
                st.error(f"Format de coordonnées invalide. Exemple attendu : {default_coords}. Erreur : {error}")

        # Affichage stable : lu depuis session_state, donc survit aux reruns
        # déclenchés par l'interaction avec la carte Folium ci-dessous.
        if st.session_state.get("res_sim") is not None:
            res_sim = st.session_state["res_sim"]
            simulated_poly = st.session_state["simulated_poly"]

            st.success("Simulation calculée avec succès !")
            col_res, col_map = st.columns([1, 1])

            with col_res:
                render_diagnostic(res_sim)
                if not res_sim["details"]:
                    st.balloons()

            with col_map:
                st.write("### Localisation de la parcelle simulée")
                m_sim = build_base_map(gdf_cadastre)
                add_new_parcel_layer(m_sim, simulated_poly, res_sim)
                st_folium(m_sim, width="100%", height=400, key="result_map_sim")
else:
    st.error(f"Impossible de démarrer l'application car le fichier '{DATA_PATH}' est introuvable ou illisible.")
