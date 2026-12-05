"""Catégories du quiz et sous-thèmes utilisés pour varier la génération.

L'appli lit la liste des catégories (id, nom, icône) dans index.json : en ajouter une ici
suffit, sans nouvel APK. Les icônes restent des emojis anciens (Unicode <= 9) pour
s'afficher sur les vieilles Fire TV (Android 7).
"""

CATEGORIES = [
    {
        "id": "culture", "name": "Culture générale", "icon": "💡",
        "themes": [
            "expressions et proverbes français", "mythologie grecque et romaine", "inventions et inventeurs",
            "langue française et orthographe", "symboles et emblèmes", "objets du quotidien et leur histoire",
            "chiffres et nombres célèbres", "religions et fêtes du monde", "unités de mesure", "monnaies du monde",
            "métiers et vocabulaire", "couleurs et pierres précieuses",
        ],
    },
    {
        "id": "histoire", "name": "Histoire", "icon": "🏰",
        "themes": [
            "Égypte ancienne", "Grèce antique", "Rome antique", "Moyen Âge", "Renaissance", "grandes découvertes",
            "rois et reines de France", "Révolution française", "Napoléon et l'Empire", "XIXe siècle",
            "Première Guerre mondiale", "Seconde Guerre mondiale", "guerre froide", "décolonisation",
            "histoire des États-Unis", "Ve République", "conquête spatiale", "personnages historiques célèbres",
        ],
    },
    {
        "id": "geo", "name": "Géographie", "icon": "🌍",
        "themes": [
            "capitales d'Europe", "capitales d'Afrique", "capitales d'Asie", "capitales des Amériques",
            "fleuves et rivières", "montagnes et volcans", "îles et archipels", "déserts", "océans et mers",
            "pays et frontières", "grandes villes du monde", "monuments du monde", "langues parlées dans le monde",
            "États des États-Unis", "drapeaux (décrits en mots)", "climats et paysages",
        ],
    },
    {
        "id": "sciences", "name": "Sciences & nature", "icon": "🔬",
        "themes": [
            "corps humain", "animaux sauvages", "oiseaux", "insectes", "vie marine", "plantes et arbres",
            "astronomie et système solaire", "chimie et éléments", "physique", "mathématiques",
            "météo et climat", "dinosaures", "médecine", "géologie", "grands scientifiques", "énergie",
        ],
    },
    {
        "id": "cinema", "name": "Cinéma & séries", "icon": "🎬",
        "themes": [
            "comédies françaises", "films cultes des années 80", "films cultes des années 90",
            "films d'animation", "sagas de science-fiction", "films de super-héros", "réalisateurs célèbres",
            "acteurs et actrices français", "acteurs et actrices d'Hollywood", "séries télévisées américaines",
            "séries françaises", "répliques cultes", "musiques de films", "César et Oscars (palmarès passés)",
            "films d'horreur et thrillers", "westerns",
        ],
    },
    {
        "id": "musique", "name": "Musique", "icon": "🎵",
        "themes": [
            "chanson française", "variété française des années 80", "rock", "pop internationale",
            "musique classique", "rap français", "instruments de musique", "comédies musicales", "Eurovision",
            "groupes mythiques", "jazz et blues", "disco et funk", "solfège et vocabulaire musical",
            "chanteurs et chanteuses disparus",
        ],
    },
    {
        "id": "sport", "name": "Sport", "icon": "⚽",
        "themes": [
            "football", "Coupe du monde de football", "rugby", "tennis", "Tour de France et cyclisme",
            "Jeux olympiques", "Formule 1", "basket-ball", "règles des sports", "sports d'hiver",
            "athlétisme", "sportifs français légendaires", "sports de combat", "voile et sports nautiques",
            "golf", "handball",
        ],
    },
    {
        "id": "arts", "name": "Arts & littérature", "icon": "🎨",
        "themes": [
            "littérature française classique", "romans du XXe siècle", "littérature étrangère", "poésie",
            "théâtre", "peinture", "peintres impressionnistes", "sculpture", "architecture", "musées du monde",
            "bande dessinée franco-belge", "mangas", "philosophie", "contes et fables", "personnages de romans",
        ],
    },
    {
        "id": "gastro", "name": "Gastronomie", "icon": "🧀",
        "themes": [
            "cuisine française", "fromages", "vins et régions viticoles", "desserts et pâtisserie",
            "cuisine italienne", "cuisine asiatique", "cuisine du monde", "fruits et légumes", "épices et herbes",
            "spécialités régionales françaises", "boissons", "techniques et vocabulaire de cuisine",
            "chefs et restaurants célèbres", "pains et viennoiseries",
        ],
    },
    {
        "id": "tech", "name": "Jeux vidéo & tech", "icon": "🎮",
        "themes": [
            "jeux vidéo des années 80 et 90", "consoles de jeux", "personnages de jeux vidéo",
            "histoire de l'informatique", "internet et web", "entreprises de la tech",
            "téléphones et smartphones", "inventions électroniques", "vocabulaire informatique",
            "robots et intelligence artificielle", "jeux de société", "espace et technologie",
        ],
    },
    {
        "id": "france", "name": "France", "icon": "🐓",
        "themes": [
            "régions françaises", "départements et préfectures", "Paris et ses monuments", "fleuves de France",
            "traditions et fêtes françaises", "personnalités françaises", "institutions françaises",
            "spécialités culinaires régionales", "villes de France", "châteaux de France",
            "Outre-mer français", "expressions régionales", "inventions françaises", "symboles de la République",
        ],
    },
    {
        "id": "enfants", "name": "Spécial enfants", "icon": "🎈",
        "themes": [
            "dessins animés", "animaux de la ferme", "animaux du monde", "contes de fées", "films Disney et Pixar",
            "couleurs et formes", "corps humain (pour enfants)", "nature et saisons", "super-héros",
            "dinosaures (pour enfants)", "planètes (pour enfants)", "comptines et chansons enfantines",
        ],
        # Pour cette catégorie, les niveaux sont relatifs à un enfant de 6 à 12 ans.
        "kids": True,
    },
]

BY_ID = {c["id"]: c for c in CATEGORIES}
