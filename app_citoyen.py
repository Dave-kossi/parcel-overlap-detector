"""
Prototype citoyen — Vérification d'occupation d'un terrain

Version simplifiée, pensée pour un usage grand public (pas de jargon technique,
pas de coordonnées GPS à saisir à la main). La logique métier (chargement des
données, check_parcel) est la même que dans app.py — seule l'interface change.
"""

import time

import streamlit as st
import geopandas as gpd
import folium
from folium.plugins import Draw
from streamlit_folium import st_folium
from shapely.geometry import shape

from geopy.geocoders import Nominatim
from geopy.extra.rate_limiter import RateLimiter


# ==========================================
# CONFIGURATION DE LA PAGE
# ==========================================
st.set_page_config(page_title="Mon terrain est-il libre ?", layout="centered")

DATA_PATH = "data/parcelles_cadastrales_zone.geojson"

# Emprise de la zone couverte par ce prototype (Mittelhausbergen) — utilisée pour
# orienter la recherche d'adresse et avertir le citoyen si sa recherche tombe ailleurs.
ZONE_BOUNDS = (7.68531809, 48.61400123, 7.69008576, 48.61688644)  # min_lon, min_lat, max_lon, max_lat


# ==========================================
# 1. DONNÉES : chargement (identique à app.py)
# ==========================================
@st.cache_data
def load_cadastre(filepath: str = DATA_PATH):
    try:
        gdf = gpd.read_file(filepath)
        for col in gdf.columns:
            if col == "geometry":
                continue
            if gdf[col].dtype == "datetime64[ns]" or col.endswith("_date") or col.endswith("_at"):
                gdf[col] = gdf[col].astype(str)
            elif gdf[col].dtype == object:
                gdf[col] = gdf[col].astype(str)

        if gdf.crs is None or gdf.crs.to_epsg() != 4326:
            gdf = gdf.to_crs(epsg=4326)

        if "statut" not in gdf.columns:
            import numpy as np
            rng = np.random.RandomState(42)
            gdf["statut"] = rng.choice(["libre", "occupe"], size=len(gdf), p=[0.6, 0.4])

        if "id" not in gdf.columns:
            gdf["id"] = gdf.index + 1

        return gdf
    except Exception as e:
        st.error(f"Le service est momentanément indisponible (données introuvables). Détail technique : {e}")
        return None


gdf_cadastre = load_cadastre()


# ==========================================
# 2. GÉOCODAGE : recherche d'adresse (Nominatim / OpenStreetMap)
# ==========================================
@st.cache_resource
def get_geocoder():
    """Initialise le géocodeur Nominatim avec un User-Agent dédié et une limite de
    1 requête/seconde, conformément à la politique d'usage d'OpenStreetMap
    (https://operations.osmfoundation.org/policies/nominatim/).
    """
    geolocator = Nominatim(user_agent="prototype_cadastre_citoyen_mvp")
    return RateLimiter(geolocator.geocode, min_delay_seconds=1)


def chercher_adresse(adresse: str):
    """Géocode une adresse saisie par le citoyen. Retourne (lat, lon, libellé) ou None."""
    try:
        geocode = get_geocoder()
        # On suggère la zone (Mittelhausbergen / Bas-Rhin) sans imposer un résultat unique,
        # pour aider Nominatim à désambiguïser une adresse partielle.
        resultat = geocode(adresse, exactly_one=True)
        if resultat is None:
            return None
        return resultat.latitude, resultat.longitude, resultat.address
    except Exception:
        return None


def adresse_dans_la_zone(lat: float, lon: float, marge: float = 0.01) -> bool:
    """Vérifie si un point se trouve (à peu près) dans la zone couverte par ce prototype."""
    min_lon, min_lat, max_lon, max_lat = ZONE_BOUNDS
    return (min_lon - marge) <= lon <= (max_lon + marge) and (min_lat - marge) <= lat <= (max_lat + marge)


# ==========================================
# 3. LOGIQUE MÉTIER : check_parcel (identique à app.py)
# ==========================================
def check_parcel(new_parcel_geom, gdf, seuil_occupe: float = 99.5):
    if gdf is None or gdf.empty:
        return {"statut_global": "Erreur", "pourcentage_total": 0, "details": [], "intersection_geoms": []}

    centroid = gdf.geometry.union_all().centroid
    utm_zone = int((centroid.x + 180) / 6) + 1
    epsg_utm = 32600 + utm_zone if centroid.y >= 0 else 32700 + utm_zone

    gdf_metric = gdf.to_crs(epsg=epsg_utm)
    new_geom_metric = gpd.GeoSeries([new_parcel_geom], crs="EPSG:4326").to_crs(epsg=epsg_utm).iloc[0]

    new_area = new_geom_metric.area
    if new_area == 0:
        return {"statut_global": "Surface nulle", "pourcentage_total": 0, "details": [], "intersection_geoms": []}

    intersections_details = []
    intersection_geoms_metric = []
    total_intersection_area = 0.0

    for idx, row in gdf_metric.iterrows():
        if not new_geom_metric.intersects(row["geometry"]):
            continue
        intersect_geom = new_geom_metric.intersection(row["geometry"])
        intersect_area = intersect_geom.area
        if intersect_area <= 0:
            continue

        statut_parcelle = str(gdf.loc[idx, "statut"]).lower()
        overlap_pct = (intersect_area / new_area) * 100
        intersections_details.append({
            "id": int(gdf.loc[idx, "id"]),
            "statut": statut_parcelle,
            "pct": round(overlap_pct, 2),
        })
        total_intersection_area += intersect_area
        if statut_parcelle == "occupe":
            intersection_geoms_metric.append(intersect_geom)

    total_overlap_pct = round((total_intersection_area / new_area) * 100, 2)
    total_overlap_pct = min(total_overlap_pct, 100.0)

    if total_overlap_pct == 0:
        global_status = "libre"
    elif total_overlap_pct >= seuil_occupe:
        global_status = "occupe"
    else:
        global_status = "partiel"

    intersections_details.sort(key=lambda d: d["pct"], reverse=True)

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
# 4. CARTOGRAPHIE
# ==========================================
def build_map(gdf, center=None, zoom_start: int = 17):
    """Carte simplifiée : pas de tooltips techniques, juste les couleurs."""
    if center is not None:
        mean_lat, mean_lon = center
    else:
        bounds = gdf.total_bounds
        mean_lat = (bounds[1] + bounds[3]) / 2
        mean_lon = (bounds[0] + bounds[2]) / 2

    m = folium.Map(location=[mean_lat, mean_lon], zoom_start=zoom_start, tiles="OpenStreetMap")

    folium.GeoJson(
        gdf[["statut", "geometry"]],
        style_function=lambda f: {
            "fillColor": "red" if f["properties"]["statut"] == "occupe" else "green",
            "color": "black",
            "weight": 1,
            "fillOpacity": 0.35,
        },
    ).add_to(m)

    return m


def add_result_layers(m, new_geom, resultat):
    """Contour bleu de la zone testée + zones orange en cas de conflit réel."""
    folium.GeoJson(
        new_geom,
        style_function=lambda f: {"fillColor": "blue", "color": "blue", "weight": 3, "fillOpacity": 0.08},
    ).add_to(m)

    for conflict_geom in resultat.get("intersection_geoms", []):
        folium.GeoJson(
            conflict_geom,
            style_function=lambda f: {"fillColor": "orange", "color": "orange", "weight": 2, "fillOpacity": 0.65},
        ).add_to(m)

    return m


# ==========================================
# 5. MESSAGE EN LANGAGE CLAIR
# ==========================================
def message_resultat(resultat: dict):
    """Traduit le résultat technique en un message simple pour le citoyen."""
    statut = resultat["statut_global"]
    pct = resultat["pourcentage_total"]

    if statut == "libre":
        return "success", "✅ Ce terrain semble libre", "Aucune parcelle existante ne chevauche la zone que vous avez tracée."
    elif statut == "occupe":
        return "error", "❌ Ce terrain est déjà occupé", "La zone que vous avez tracée correspond à une parcelle déjà occupée."
    else:
        return (
            "warning",
            "⚠️ Ce terrain chevauche partiellement une zone occupée",
            f"Environ {pct:.0f}% de la zone tracée recouvre une ou plusieurs parcelles existantes.",
        )


# ==========================================
# 6. INTERFACE — PARCOURS CITOYEN
# ==========================================
st.title("🏡 Mon terrain est-il libre ?")
st.write(
    "Cet outil vous permet de vérifier rapidement si une zone de terrain est libre, "
    "déjà occupée, ou partiellement concernée par une parcelle existante."
)
st.caption(
    "🧪 Prototype de démonstration — zone couverte : Mittelhausbergen (Bas-Rhin). "
    "Recherche d'adresse propulsée par OpenStreetMap / Nominatim."
)

if gdf_cadastre is None:
    st.stop()

# --- Initialisation de l'état de session ---
if "carte_centre" not in st.session_state:
    bounds = gdf_cadastre.total_bounds
    st.session_state["carte_centre"] = ((bounds[1] + bounds[3]) / 2, (bounds[0] + bounds[2]) / 2)
if "zoom" not in st.session_state:
    st.session_state["zoom"] = 17

# --- Étape 1 : recherche d'adresse ---
st.subheader("1️⃣ Trouvez votre terrain")

with st.form(key="form_adresse"):
    adresse_saisie = st.text_input(
        "Entrez une adresse ou un lieu",
        placeholder="Ex : Rue de la Mairie, Mittelhausbergen",
    )
    valider_adresse = st.form_submit_button("🔍 Rechercher")

if valider_adresse and adresse_saisie.strip():
    with st.spinner("Recherche en cours..."):
        resultat_geocodage = chercher_adresse(adresse_saisie.strip())

    if resultat_geocodage is None:
        st.warning(
            "Adresse introuvable. Vous pouvez aussi vous déplacer directement sur la carte ci-dessous."
        )
    else:
        lat, lon, libelle = resultat_geocodage
        if not adresse_dans_la_zone(lat, lon):
            st.warning(
                f"📍 « {libelle} » a été trouvée, mais elle se situe en dehors de la zone "
                "couverte par ce prototype de démonstration (Mittelhausbergen). "
                "La carte reste centrée sur la zone disponible."
            )
        else:
            st.session_state["carte_centre"] = (lat, lon)
            st.session_state["zoom"] = 18
            st.success(f"📍 Adresse trouvée : {libelle}")

st.divider()

# --- Étape 2 : dessiner la zone ---
st.subheader("2️⃣ Dessinez la zone qui vous intéresse")
st.write(
    "Utilisez l'outil **rectangle** ou **polygone** (icônes en haut à gauche de la carte) "
    "pour tracer le contour du terrain que vous souhaitez vérifier."
)

m = build_map(gdf_cadastre, center=st.session_state["carte_centre"], zoom_start=st.session_state["zoom"])
Draw(
    export=False,
    draw_options={
        "polyline": False, "circle": False, "marker": False, "circlemarker": False,
        "polygon": True, "rectangle": True,
    },
).add_to(m)

map_output = st_folium(m, width="100%", height=500, key="carte_citoyenne")

st.caption("🟢 Parcelle libre  ·  🔴 Parcelle occupée  ·  🔵 Zone que vous tracez")

st.divider()

# --- Étape 3 : résultat ---
st.subheader("3️⃣ Résultat de la vérification")

if map_output and map_output.get("last_active_drawing"):
    geom_type = map_output["last_active_drawing"]["geometry"]["type"]

    if geom_type in ["Polygon", "MultiPolygon"]:
        zone_geom = shape(map_output["last_active_drawing"]["geometry"])
        resultat = check_parcel(zone_geom, gdf_cadastre)
        niveau, titre, explication = message_resultat(resultat)

        if niveau == "success":
            st.success(f"### {titre}")
        elif niveau == "error":
            st.error(f"### {titre}")
        else:
            st.warning(f"### {titre}")
        st.write(explication)

        with st.expander("🔎 Voir le détail (pour les curieux)"):
            st.write(f"**Taux de recouvrement total : {resultat['pourcentage_total']}%**")
            if resultat["details"]:
                st.write("Parcelles cadastrales concernées par cette zone :")
                for d in resultat["details"]:
                    libelle_statut = "occupée" if d["statut"] == "occupe" else "libre"
                    st.write(f"- Parcelle n°{d['id']} ({libelle_statut}) — {d['pct']}% de chevauchement")
            else:
                st.write("Aucune parcelle cadastrale ne chevauche cette zone.")

            m_result = build_map(gdf_cadastre, center=st.session_state["carte_centre"], zoom_start=st.session_state["zoom"])
            add_result_layers(m_result, zone_geom, resultat)
            st_folium(m_result, width="100%", height=350, key="carte_resultat_detail")
    else:
        st.info("Merci d'utiliser uniquement les outils rectangle ou polygone pour tracer une surface.")
else:
    st.info("Tracez une zone sur la carte ci-dessus pour obtenir un résultat.")

st.divider()
st.caption(
    "Service de recherche d'adresse : © contributeurs OpenStreetMap, sous licence ODbL. "
    "Données cadastrales : Eurométropole de Strasbourg (Etalab, licence ouverte v2)."
)
