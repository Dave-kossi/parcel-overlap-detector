# MVP — Plateforme de Gestion Cadastrale

## Contenu du projet

```
projet_cadastre/
├── data/
│   └── parcelles_cadastrales_zone.geojson   # 48 parcelles (Mittelhausbergen) extraites du cadastre complet
├── notebook_cadastre_mvp.ipynb              # Notebook pédagogique, étape par étape
├── app.py                                   # Application Streamlit technique (mode dessin + mode coordonnées)
├── app_citoyen.py                           # Prototype grand public (recherche d'adresse + dessin simplifié)
├── requirements.txt
└── README.md
```

## Origine des données

Le fichier `data/parcelles_cadastrales_zone.geojson` est un sous-ensemble de **48 parcelles**
extrait du jeu de données complet fourni (227 792 parcelles, Eurométropole de Strasbourg,
open data Etalab, licence ouverte v2). Le fichier complet étant trop volumineux pour un
rendu cartographique interactif fluide, une zone géographique réduite (un petit îlot de la
commune de Mittelhausbergen) a été sélectionnée par bounding box. Le code d'extraction
est fourni en annexe du notebook si vous souhaitez l'appliquer à une autre zone.

## Installation

```bash
pip install -r requirements.txt
```

## 1. Notebook pédagogique

```bash
jupyter notebook notebook_cadastre_mvp.ipynb
```

Le notebook construit la logique pas à pas : chargement des données, simulation du statut
foncier, visualisation, fonction `check_parcel`, puis trois scénarios de test (libre,
occupé, chevauchement partiel), avant un mode dessin et un mode coordonnées manuelles.

## 2. Application Streamlit technique

```bash
streamlit run app.py
```

L'application reprend la même logique métier que le notebook (chargement, `check_parcel`,
cartographie) et l'enveloppe dans une interface utilisateur avec deux modes :

- **Mode Dessin Interactif** : tracez un polygone ou un rectangle directement sur la carte,
  l'analyse se déclenche automatiquement.
- **Mode Test par Coordonnées** : saisissez une liste de points `[longitude, latitude]`
  pour tester une géométrie précise. **Ce mode est destiné aux développeurs / tests**, pas
  à un usage grand public — voir `app_citoyen.py` ci-dessous pour ce cas.

Dans les deux modes, le résultat est affiché avec le code couleur :
- 🟢 **Vert** = parcelle existante libre
- 🔴 **Rouge** = parcelle existante occupée
- 🔵 **Contour bleu** = périmètre complet de la nouvelle parcelle testée (intérieur transparent)
- 🟠 **Orange** = zone exacte de chevauchement avec une parcelle déjà **occupée** (un chevauchement avec une parcelle libre n'est pas marqué en orange, mais reste compté dans le pourcentage global et listé dans le tableau des conflits)

## 3. Prototype grand public — `app_citoyen.py`

```bash
streamlit run app_citoyen.py
```

Version simplifiée pour un **citoyen non technique**, pensée comme un parcours en 3 étapes :

1. **Recherche d'adresse** (texte libre, ex. "Rue de la Mairie, Mittelhausbergen") — la carte
   se centre automatiquement dessus. Géocodage via Nominatim/OpenStreetMap (gratuit, sans clé API).
2. **Dessin de la zone** directement sur la carte (rectangle ou polygone), sans aucune
   coordonnée GPS à saisir.
3. **Résultat en langage clair** : "✅ Ce terrain semble libre" / "❌ Ce terrain est déjà
   occupé" / "⚠️ Ce terrain chevauche partiellement une zone occupée", avec un panneau
   "Voir le détail" optionnel pour les utilisateurs curieux (liste des parcelles concernées,
   pourcentages).

**Limites de ce prototype, à connaître :**
- La recherche d'adresse n'a de sens que pour des lieux situés dans (ou proches de) la zone
  de démonstration couverte par les données (Mittelhausbergen, 48 parcelles). Une adresse
  hors zone est détectée et signalée, mais ne peut pas être analysée — il n'y a pas de
  cadastre chargé pour le reste du territoire.
- Le service Nominatim est gratuit mais limité à 1 requête/seconde et destiné à un usage
  occasionnel déclenché par l'utilisateur (ce qui correspond à notre cas d'usage). Pour une
  mise en production avec un volume d'utilisateurs important, prévoir un service de
  géocodage dédié (avec clé API) plutôt que l'API publique Nominatim.
- Le statut "libre/occupé" reste **simulé aléatoirement** (voir section suivante) : ce
  prototype démontre le parcours utilisateur, pas une donnée d'occupation réelle.

## Fonction clé : `check_parcel(new_parcel_geom, gdf)`

Reçoit une géométrie Shapely (en EPSG:4326) et le GeoDataFrame du cadastre existant.
Reprojette en UTM local pour des calculs d'aire en m² fiables, calcule les intersections,
et retourne :

```python
{
    "statut_global": "Libre ✅" | "Chevauchement Partiel ⚠️" | "Occupé (Intersection Totale) ❌",
    "pourcentage_total": float,   # % de la nouvelle parcelle recouvert au total
    "details": [
        {"ID Parcelle": int, "Référence cadastrale": str, "Statut Foncier": str, "Empiètement (%)": float},
        ...
    ]
}
```

## Corrections apportées par rapport à la première version du script

- **Affichage en bleu de la nouvelle parcelle** : la version initiale dessinait la
  nouvelle parcelle via l'outil Folium `Draw` mais ne la réaffichait jamais après analyse —
  elle restait donc invisible sur une carte de résultat. L'app affiche maintenant une carte
  de résultat dédiée avec le contour de la nouvelle parcelle en bleu.
- **Zones de conflit en orange** : `check_parcel` calcule désormais la géométrie exacte
  de chaque intersection (pas seulement son pourcentage). Les zones qui chevauchent une
  parcelle déjà **occupée** sont affichées en orange par-dessus le contour bleu, pour
  repérer immédiatement où se situe le conflit réel sur le terrain.
- **Stabilité de l'affichage (Mode Test par Coordonnées)** : le résultat est désormais
  stocké dans `st.session_state`. Sans ça, la carte de résultat (elle-même un composant
  interactif `st_folium`) déclenchait un rerun du script qui réinitialisait le bouton et
  faisait disparaître l'affichage juste après son apparition.
- **Filtrage des faux conflits à 0%** : un polygone qui touche juste un bord ou un coin
  d'une parcelle voisine déclenchait une intersection avec une aire nulle, listée à tort
  comme un conflit à 0% d'empiètement. Ces cas sont désormais filtrés.
- **`unary_union` déprécié** : remplacé par `union_all()` (API GeoPandas récente).
- **Tri des conflits** : la liste des parcelles en conflit est triée par empiètement
  décroissant, pour mettre en avant les chevauchements les plus significatifs.
