import base64
import html
import io
import os
import re
import sqlite3
import time
import uuid

import streamlit as st

# ------------------------------------------------------------
# Grundeinstellungen
# ------------------------------------------------------------
st.set_page_config(page_title="Tausch-Rausch",
                   page_icon="logo.png" if os.path.exists("logo.png") else None,
                   layout="wide", initial_sidebar_state="collapsed")

BORDEAUX = "#A5083F"
CREME = "#FFF1DC"
SENT = "#FFE3B0"


def labels_laden():
    """Liest die Kategorien aus labels.txt (Teachable Machine)."""
    standard = ["Hose", "T-shirt", "Pullover", "Mütze", "Schal",
                "Kleid", "Rock", "Handschuhe", "Schuhe"]
    try:
        with open("labels.txt", encoding="utf-8") as f:
            paare = re.findall(r"(\d+)\s+(\S+)", f.read())
        paare.sort(key=lambda p: int(p[0]))
        namen = [p[1] for p in paare]
        return namen if namen else standard
    except Exception:
        return standard


KATEGORIEN = labels_laden()

NAV = [("start", "Start"), ("search", "Suchen"), ("upload", "Hochladen"),
       ("chat", "Chat"), ("profile", "Profil")]

NAV_AKTIV = {"start": "start", "search": "search", "detail": "search",
             "upload": "upload", "success": "upload", "chat": "chat",
             "chatdetail": "chat", "profile": "profile",
             "profile_edit": "profile"}

DB_ORDNER = "daten"
DB_PFAD = os.path.join(DB_ORDNER, "tauschrausch.db")


# ------------------------------------------------------------
# Datenbank (gemeinsam für alle Nutzerinnen und Nutzer)
# ------------------------------------------------------------
def db():
    os.makedirs(DB_ORDNER, exist_ok=True)
    con = sqlite3.connect(DB_PFAD, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def abfrage(sql, params=(), eins=False):
    con = db()
    try:
        cur = con.execute(sql, params)
        return cur.fetchone() if eins else cur.fetchall()
    finally:
        con.close()


def ausfuehren(sql, params=()):
    con = db()
    try:
        cur = con.execute(sql, params)
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


@st.cache_resource
def tabellen_anlegen():
    con = db()
    con.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, name TEXT DEFAULT '', klasse TEXT DEFAULT '',
        tel TEXT DEFAULT '', mail TEXT DEFAULT '', bild BLOB);
    CREATE TABLE IF NOT EXISTS ads (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, kat TEXT,
        tauschen INTEGER, verkaufen INTEGER, preis TEXT, beschr TEXT,
        bild BLOB, created REAL);
    CREATE TABLE IF NOT EXISTS favs (
        user_id TEXT, ad_id INTEGER, PRIMARY KEY (user_id, ad_id));
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ad_id INTEGER, sender TEXT,
        receiver TEXT, text TEXT, ts REAL);
    """)
    con.commit()
    con.close()
    return True


ADS_SQL = ("SELECT a.*, u.name AS uname, u.klasse AS uklasse, u.tel AS utel "
           "FROM ads a JOIN users u ON u.id = a.user_id")


# ------------------------------------------------------------
# Start / Zustand (ohne Anmeldung)
# ------------------------------------------------------------
def init():
    s = st.session_state
    tabellen_anlegen()
    if "uid" not in s:
        uid = st.query_params.get("u", "")
        if not uid or not uid.isalnum() or len(uid) > 64:
            uid = uuid.uuid4().hex[:16]
        st.query_params["u"] = uid
        s.uid = uid
        s.page = "start"
        s.detail_id = None
        s.zurueck = "search"
        s.filter = "Alle"
        s.profile_tab = "meine Anzeigen"
        s.chat_ad = None
        s.chat_partner = None
        # Auswahl Tauschen / Verkaufen (eigene Namen, damit es keinen
        # Konflikt mit den Button-Schlüsseln gibt)
        s.val_t = True
        s.val_v = False
        s.nonce = 0
        ausfuehren("INSERT OR IGNORE INTO users(id) VALUES (?)", (uid,))


def go(page):
    st.session_state.page = page


def open_detail(ad_id, zurueck):
    s = st.session_state
    s.detail_id = ad_id
    s.zurueck = zurueck
    s.page = "detail"


def open_chat(ad_id, partner):
    s = st.session_state
    s.chat_ad = ad_id
    s.chat_partner = partner
    s.page = "chatdetail"


def toggle_fav(ad_id):
    uid = st.session_state.uid
    da = abfrage("SELECT 1 FROM favs WHERE user_id=? AND ad_id=?",
                 (uid, ad_id), eins=True)
    if da:
        ausfuehren("DELETE FROM favs WHERE user_id=? AND ad_id=?",
                   (uid, ad_id))
    else:
        ausfuehren("INSERT OR IGNORE INTO favs VALUES (?, ?)", (uid, ad_id))


def anzeige_loeschen(ad_id):
    ausfuehren("DELETE FROM ads WHERE id=? AND user_id=?",
               (ad_id, st.session_state.uid))
    ausfuehren("DELETE FROM favs WHERE ad_id=?", (ad_id,))
    st.session_state.page = "profile"


def meine_favs():
    rows = abfrage("SELECT ad_id FROM favs WHERE user_id=?",
                   (st.session_state.uid,))
    return {r["ad_id"] for r in rows}


def mein_profil():
    return abfrage("SELECT * FROM users WHERE id=?",
                   (st.session_state.uid,), eins=True)


# ------------------------------------------------------------
# Bilder
# ------------------------------------------------------------
def bild_verkleinern(daten, maxkante=700):
    try:
        from PIL import Image, ImageOps
        b = Image.open(io.BytesIO(daten))
        b = ImageOps.exif_transpose(b).convert("RGB")
        b.thumbnail((maxkante, maxkante))
        out = io.BytesIO()
        b.save(out, "JPEG", quality=80)
        return out.getvalue()
    except Exception:
        return daten


def data_uri(blob):
    mime = "image/png" if blob[:4] == b"\x89PNG" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(blob).decode()}"


def svg_uri(svg):
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def schule_html():
    """Bild der Schule (schule.png) für die Startseite."""
    for name in ["schule.png", "Schule.png", "schule.PNG", "schule.jpg",
                 "schule.jpeg"]:
        if os.path.exists(name):
            with open(name, "rb") as f:
                daten = f.read()
            mime = "image/png" if name.lower().endswith(".png") else "image/jpeg"
            b64 = base64.b64encode(daten).decode()
            return (f'<img src="data:{mime};base64,{b64}" class="schule">')
    return ('<div style="height:170px;text-align:center;color:#999;'
            'padding-top:70px">(Datei „schule.png“ fehlt im Repository)</div>')


# ------------------------------------------------------------
# KI: Teachable-Machine-Modell
# ------------------------------------------------------------
@st.cache_resource(show_spinner="KI wird geladen ...")
def lade_modell():
    try:
        from tensorflow.keras.models import load_model
    except Exception:
        from keras.models import load_model
    return load_model("keras_model.h5", compile=False)


@st.cache_data(show_spinner="Die KI erkennt die Kategorie ...")
def erkenne_kategorie(daten: bytes):
    """Gibt (Kategorie, Sicherheit) zurück."""
    import numpy as np
    from PIL import Image, ImageOps
    modell = lade_modell()
    bild = Image.open(io.BytesIO(daten))
    bild = ImageOps.exif_transpose(bild).convert("RGB")
    bild = ImageOps.fit(bild, (224, 224), Image.Resampling.LANCZOS)
    arr = (np.asarray(bild).astype(np.float32) / 127.5) - 1
    pred = modell.predict(arr.reshape(1, 224, 224, 3), verbose=0)[0]
    i = int(np.argmax(pred))
    if i >= len(KATEGORIEN):
        raise ValueError("labels.txt passt nicht zum Modell")
    return KATEGORIEN[i], float(pred[i])


# ------------------------------------------------------------
# Symbole (gezeichnet, keine Emojis)
# ------------------------------------------------------------
def icon_svg(name, farbe="#000"):
    innen = {
        "start": f'<path d="M5 11 L12 4 L19 11 V20 H5 Z M10 20 V14 H14 V20" '
                 f'stroke="{farbe}"/>',
        "search": f'<circle cx="10" cy="10" r="6" stroke="{farbe}"/>'
                  f'<path d="M14.5 14.5 L20 20" stroke="{farbe}"/>',
        "upload": f'<path d="M12 4 V20 M4 12 H20" stroke="{farbe}"/>',
        "chat": f'<path d="M12 4 C7 4 3 7 3 11 C3 13 4 14.7 5.6 16 L5 20 '
                f'L9.5 17.8 C10.3 18 11.1 18.1 12 18.1 C17 18.1 21 15 21 11 '
                f'C21 7 17 4 12 4 Z" stroke="{farbe}"/>'
                f'<path d="M8.5 11 H8.6 M12 11 H12.1 M15.5 11 H15.6" '
                f'stroke="{farbe}" stroke-width="2.4"/>',
        "profile": f'<circle cx="12" cy="7" r="3.5" stroke="{farbe}"/>'
                   f'<path d="M5 21 C6 10 18 10 19 21" stroke="{farbe}"/>',
    }[name]
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
            'fill="none" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round">{innen}</svg>')


HERZ_AUS = svg_uri(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<path d="M12 21 C12 21 4 15.7 4 10 C4 6 9.5 4.5 12 8 C14.5 4.5 20 6 20 10 '
    'C20 15.7 12 21 12 21 Z" fill="#fff" stroke="#000" stroke-width="1.8" '
    'stroke-linejoin="round"/></svg>')
HERZ_VOLL = svg_uri(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    f'<path d="M12 21 C12 21 4 15.7 4 10 C4 6 9.5 4.5 12 8 C14.5 4.5 20 6 20 10 '
    f'C20 15.7 12 21 12 21 Z" fill="{BORDEAUX}" stroke="{BORDEAUX}" '
    'stroke-width="1.8" stroke-linejoin="round"/></svg>')

# Grüner Kreis mit weißem Haken (für ausgewähltes Tauschen / Verkaufen)
GRUENER_HAKEN = svg_uri(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    '<circle cx="12" cy="12" r="11" fill="#2e9e4f"/>'
    '<path d="M6.5 12.5 L10.5 16.5 L17.5 8" fill="none" stroke="#fff" '
    'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>'
    '</svg>')


def logo_html(farbe="#ffffff"):
    if os.path.exists("logo.png"):
        with open("logo.png", "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        return f'<img src="data:image/png;base64,{b64}" style="height:48px">'
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="86" height="50" viewBox="0 0 86 50">
<g stroke="{farbe}" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round">
<line x1="20" y1="3" x2="20" y2="44"/>
<line x1="12" y1="10" x2="28" y2="10"/>
<path d="M11 31 A9 9 0 0 1 29 31"/>
<path d="M26 28.5 L29 32 L32.5 28.5"/>
<path d="M29 31 A9 9 0 0 1 11 31"/>
<path d="M8 33.5 L11 30 L14.5 33.5"/>
</g>
<text x="44" y="23" font-family="Arial, Helvetica, sans-serif" font-size="19"
 font-weight="bold" fill="{farbe}">TU</text>
<text x="44" y="43" font-family="Arial, Helvetica, sans-serif" font-size="19"
 font-weight="bold" fill="{farbe}">ES</text>
</svg>"""
    return f'<img src="{svg_uri(svg)}" style="height:48px">'


def avatar_html(blob, groesse=150):
    if blob:
        return (f'<img src="{data_uri(blob)}" style="width:{groesse}px;'
                f'height:{groesse}px;border-radius:50%;object-fit:cover;'
                f'border:2px solid #000">')
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
           '<circle cx="50" cy="50" r="48" fill="#fff" stroke="#000" '
           'stroke-width="2"/><circle cx="50" cy="30" r="8" fill="none" '
           'stroke="#000" stroke-width="2"/>'
           '<path d="M30 80 C38 28 62 28 70 80" fill="none" stroke="#000" '
           'stroke-width="2"/></svg>')
    return (f'<img src="{svg_uri(svg)}" '
            f'style="width:{groesse}px;height:{groesse}px">')


HAKEN_HTML = ('<svg width="64" height="64" viewBox="0 0 24 24" fill="none">'
              '<path d="M5 12.5 L9.5 17 L19 7" stroke="#fff" stroke-width="2.4" '
              'stroke-linecap="round" stroke-linejoin="round"/></svg>')


# ------------------------------------------------------------
# Design (CSS)
# ------------------------------------------------------------
CSS_STATIC = """
<style>
header[data-testid="stHeader"], footer, #MainMenu,
[data-testid="stToolbar"], [data-testid="stDecoration"],
[data-testid="stSidebar"], [data-testid="collapsedControl"] {display:none !important;}
html, body {margin:0; padding:0; overflow-x:hidden;}
.stApp {background:#fff; font-family: Arial, Helvetica, sans-serif;
    min-height:100vh; width:100%;}
[data-testid="stAppViewContainer"], [data-testid="stMain"] {width:100% !important;
    max-width:100% !important;}
.block-container {max-width:100% !important; width:100% !important;
    padding:84px 16px 110px 16px !important; box-sizing:border-box;}

/* Spalten auch auf dem Handy nebeneinander */
[data-testid="stHorizontalBlock"] {flex-wrap:nowrap !important; gap:10px;}
[data-testid="stColumn"], [data-testid="column"] {min-width:0 !important;
    flex:1 1 0 !important; width:auto !important;}

/* Oberer bordeauxroter Balken: immer sichtbar, volle Breite */
.topbar {position:fixed; top:0; left:0; width:100%; height:68px; background:@B;
    z-index:1001; border-radius:0 0 26px 26px; padding:9px 18px;
    box-sizing:border-box;}
.topbar img {display:block;}

/* Unterer Balken: immer sichtbar, volle Breite */
.st-key-navbar {position:fixed; bottom:0; left:0; width:100%; background:#fff;
    border-top:2px solid #000; z-index:1000; padding:0 !important; gap:0 !important;}
.st-key-navbar [data-testid="stHorizontalBlock"] {gap:0 !important;}
.st-key-navbar .stButton > button {border:none !important; border-radius:0;
    width:100%; min-height:60px; padding:30px 0 4px 0; line-height:1.1;
    color:#000; align-items:flex-end;}
.st-key-navbar .stButton > button p {margin:0; font-size:10px; font-weight:700;}

/* Schaltflächen allgemein */
.stButton > button {border:2px solid #000; border-radius:0; background:#fff;
    color:#000; width:100%; font-weight:600;}
.stButton > button:hover {border-color:@B; color:@B;}
button[kind="primary"], button[data-testid="stBaseButton-primary"],
button[data-testid="stBaseButton-primaryFormSubmit"] {
    background:@B !important; color:#fff !important;
    border:2px solid @B !important; border-radius:0 !important;}

/* Startseite */
.titel {text-align:center; color:@B; font-size:40px; font-weight:bold;
    text-decoration:underline; margin:30px 0 20px 0;}
img.schule {display:block; width:100%; max-width:620px; margin:10px auto 40px auto;
    mix-blend-mode:multiply;}
.st-key-s_such, .st-key-s_hoch {width:86% !important; max-width:520px;
    align-self:center !important; margin:0 auto 22px auto;}
.st-key-s_such button, .st-key-s_hoch button {min-height:68px; width:100%;
    border-radius:0 !important;}
.st-key-s_such button p, .st-key-s_hoch button p {font-size:24px; font-weight:600;}
.st-key-s_such button span, .st-key-s_hoch button span {font-size:30px;}
.st-key-s_hoch button {border:none !important; color:@B !important;
    background:#fff !important;}

/* Texte und Karten */
.art {display:flex; align-items:center; justify-content:center;}
.art img {max-height:92%; max-width:100%;}
.karte {border:2px solid #000; background:#fff;}
.karte .txt {border-top:2px solid #000; padding:4px 6px; font-size:11px;
    line-height:1.35; min-height:66px; position:relative;}
.karte .von {position:absolute; right:6px; bottom:3px; font-size:11px;
    font-style:italic;}
.zeile {display:flex; border:2px solid #000; margin-bottom:6px; background:#fff;
    min-height:76px;}
.zeile .bild {width:90px; border-right:2px solid #000; display:flex;
    align-items:center; justify-content:center; position:relative;}
.zeile .bild img.f {max-width:80px; max-height:68px;}
.zeile .info {flex:1; padding:6px 10px; font-size:13px; line-height:1.5;
    display:flex; align-items:center;}
.zeile .mehr {width:50px; border-left:2px solid #000; display:flex;
    align-items:center; justify-content:center; font-size:20px;}
.zeile .kat {width:76px; border-left:2px solid #000; display:flex;
    flex-direction:column; align-items:center; justify-content:center;
    font-size:12px; font-weight:bold; gap:2px;}
.zeile .kat img {max-width:44px; max-height:36px;}
.herz-stat {position:absolute; top:3px; right:4px; width:20px; height:20px;
    background:url("@HERZ1") no-repeat center / contain;}
.label {font-size:12px; color:#888; margin:8px 0 2px 0;}
.feld {border:2px solid #000; padding:8px 10px; background:#fff; font-size:15px;
    min-height:22px;}
.feld.leer {color:#999;}
.erfolg {background:#2e9e4f; color:#fff; text-align:center; padding:26px 10px;
    border-radius:6px; margin-top:60px; font-size:22px; font-weight:bold;}
h3.ueb {font-size:16px; margin:14px 0 4px 0;}
.leer {text-align:center; color:#666; margin:40px 10px; font-size:15px;}
.blase {padding:8px 10px; border-radius:10px; width:62%; margin:12px 0;
    font-size:14px; line-height:1.3; word-wrap:break-word;}
.blase.them {background:@B; color:#fff; margin-right:auto;}
.blase.me {background:@S; color:#000; margin-left:auto;}

/* Ganze Karte anklickbar + Herz oben rechts */
[class*="st-key-box_"] {position:relative;}
[class*="st-key-open_"] {position:absolute !important; top:0; left:0; right:0;
    bottom:0; width:100% !important; height:100% !important; z-index:3;}
[class*="st-key-open_"] > div, [class*="st-key-open_"] .stButton {
    height:100%; width:100%;}
[class*="st-key-open_"] button {height:100%; width:100%; opacity:0;
    cursor:pointer; border:none !important;}
[class*="st-key-heart_"], [class*="st-key-heartr_"] {position:absolute !important;
    top:3px; right:5px; z-index:6; width:auto !important;}
[class*="st-key-heart_"] button, [class*="st-key-heartr_"] button {
    border:none !important; width:26px !important; height:26px !important;
    min-height:0 !important; padding:0 !important; border-radius:0 !important;}
[class*="st-key-heart_"] button p, [class*="st-key-heartr_"] button p {
    display:none;}
[class*="st-key-heart_"] button {
    background:#fff url("@HERZ0") no-repeat center / 20px 20px !important;}
[class*="st-key-heartr_"] button {
    background:#fff url("@HERZ1") no-repeat center / 20px 20px !important;}

/* Herz in der Favoritenliste im Profil (an der alten Stelle im Bild) */
[class*="st-key-heartr_p_"] {left:58px !important; right:auto !important;
    top:5px !important;}

/* Kleine Elemente */
.st-key-aendern {display:flex; justify-content:center;}
.st-key-aendern button, .st-key-zumchat button {border:none !important;
    background:transparent !important; color:#6e9bd8 !important; width:auto !important;
    font-size:13px; min-height:0; padding:0;}
.st-key-back button, .st-key-chatzurueck button {border:none !important;
    background:transparent !important; font-size:30px; width:auto !important;
    min-height:0; padding:0 8px;}
.st-key-filter button, .st-key-tabs button {border:none !important;
    background:transparent !important; font-size:16px;}

/* Eingabefelder */
.stTextInput input, .stTextArea textarea {border:2px solid #000 !important;
    border-radius:4px; background:#fff;}
[data-testid="stFileUploader"] section {border:2px dashed #000;
    border-radius:0; background:#fff; padding:0; position:relative;
    height:130px; display:block;}
[data-testid="stFileUploader"] section > div {display:none !important;}
[data-testid="stFileUploader"] section button {position:absolute; top:0; left:0;
    width:100%; height:100%; opacity:0; cursor:pointer;}
[data-testid="stFileUploader"] section::before {content:"Hochladen";
    display:flex; align-items:center; justify-content:center; height:100%;
    font-size:24px; color:#000;}

/* Chat-Eingabe */
.st-key-chatbar {position:fixed; bottom:62px; left:0; width:100%;
    background:#ccc; z-index:999; padding:6px 10px !important;}
.st-key-chatbar [data-testid="stForm"] {border:none; padding:0;}
</style>
""".replace("@HERZ0", HERZ_AUS).replace("@HERZ1", HERZ_VOLL) \
   .replace("@B", BORDEAUX).replace("@S", SENT)


def css():
    s = st.session_state
    aktiv = NAV_AKTIV.get(s.page, "start")
    nav_css = ""
    for seite, _ in NAV:
        farbe = BORDEAUX if seite == aktiv else "#000"
        uri = svg_uri(icon_svg(seite, farbe))
        nav_css += (f'.st-key-nav_{seite} button{{background:#fff url("{uri}") '
                    f'no-repeat center 6px / 24px 24px !important;}}')
    an = ("background:" + BORDEAUX + "; color:#fff;")
    aus = ("background:#FDEBEE; color:" + BORDEAUX + ";")

    # Grüner Kreis mit weißem Haken oben links bei ausgewählten Feldern
    haken_css = (
        ".st-key-m_t, .st-key-m_v {position:relative; overflow:visible;}\n")
    for key, aktiv_wert in (("m_t", s.val_t), ("m_v", s.val_v)):
        if aktiv_wert:
            haken_css += (
                f'.st-key-{key}::after {{content:""; position:absolute; '
                f'top:-9px; left:-9px; width:22px; height:22px; z-index:10; '
                f'pointer-events:none; background:url("{GRUENER_HAKEN}") '
                f'no-repeat center / contain;}}\n')

    dyn = f"""<style>
{nav_css}
.st-key-nav_{aktiv} button, .st-key-nav_{aktiv} button p {{color:{BORDEAUX} !important;}}
.st-key-flt_{s.filter} button p {{text-decoration:underline; font-weight:700;}}
.st-key-tab_{'a' if s.profile_tab == 'meine Anzeigen' else 'f'} button p {{
    text-decoration:underline; color:{BORDEAUX}; font-weight:700;}}
.st-key-m_t button {{border:2px solid {BORDEAUX} !important; border-radius:0 !important;
    {an if s.val_t else aus}}}
.st-key-m_t button p {{color:{'#fff' if s.val_t else BORDEAUX} !important;}}
.st-key-m_v button {{border:2px solid {BORDEAUX} !important; border-radius:0 !important;
    {an if s.val_v else aus}}}
.st-key-m_v button p {{color:{'#fff' if s.val_v else BORDEAUX} !important;}}
{haken_css}
{'.stApp{background:' + CREME + ';}' if s.page == 'start' else ''}
{'.block-container{padding-bottom:170px !important;}' if s.page == 'chatdetail' else ''}
</style>"""
    st.markdown(CSS_STATIC + dyn, unsafe_allow_html=True)


# ------------------------------------------------------------
# Obere und untere Leiste (immer sichtbar)
# ------------------------------------------------------------
def topbar():
    st.markdown(f'<div class="topbar">{logo_html("#ffffff")}</div>',
                unsafe_allow_html=True)


def navbar():
    with st.container(key="navbar"):
        cols = st.columns(5)
        for col, (seite, text) in zip(cols, NAV):
            with col:
                st.button(text, key=f"nav_{seite}", on_click=go, args=(seite,))


# ------------------------------------------------------------
# Hilfen für Anzeigen
# ------------------------------------------------------------
def modus_karte(ad):
    teile = []
    if ad["tauschen"]:
        teile.append("Tauschen")
    if ad["verkaufen"]:
        teile.append("Kaufen")
    return "/".join(teile)


def modus_detail(ad):
    teile = []
    if ad["verkaufen"]:
        teile.append("Verkaufen")
    if ad["tauschen"]:
        teile.append("Tauschen")
    return "/".join(teile)


def beschr_zeilen(ad):
    return [z.strip() for z in (ad["beschr"] or "").split("\n") if z.strip()]


def bild_block(ad, hoehe):
    bild = f'<img src="{data_uri(ad["bild"])}">' if ad["bild"] else ""
    return f'<div class="art" style="height:{hoehe}">{bild}</div>'


def kurz(text, n=30):
    return text if len(text) <= n else text[:n - 1] + "…"


def karte(ad, favs, ctx):
    zeilen = [modus_karte(ad)]
    if ad["preis"]:
        zeilen.append(ad["preis"])
    zeilen += beschr_zeilen(ad)
    mehr = len(zeilen) > 4
    zeilen = [kurz(z) for z in zeilen[:4]]
    if mehr:
        zeilen[-1] = "..."
    text = "<br>".join("-" + html.escape(z) if z != "..." else "..."
                       for z in zeilen)
    fav = ad["id"] in favs
    with st.container(key=f"box_{ctx}_{ad['id']}"):
        st.markdown(
            f'<div class="karte">{bild_block(ad, "clamp(110px, 26vw, 230px)")}'
            f'<div class="txt">{text}<span class="von">'
            f'{html.escape(ad["uname"] or "")}</span></div></div>',
            unsafe_allow_html=True)
        st.button("Favorit",
                  key=f"{'heartr' if fav else 'heart'}_{ctx}_{ad['id']}",
                  on_click=toggle_fav, args=(ad["id"],))
        st.button("Öffnen", key=f"open_{ctx}_{ad['id']}",
                  on_click=open_detail, args=(ad["id"], "search"))


# ------------------------------------------------------------
# Seiten
# ------------------------------------------------------------
def seite_start():
    st.markdown('<div class="titel">Tausch-Rausch</div>',
                unsafe_allow_html=True)
    st.markdown(schule_html(), unsafe_allow_html=True)
    st.button("Tauschen/Kaufen", type="primary", key="s_such",
              icon=":material/search:", on_click=go, args=("search",))
    st.button("Hochladen", key="s_hoch", icon=":material/upload:",
              on_click=go, args=("upload",))


def setze_filter(f):
    st.session_state.filter = f


def seite_suche():
    s = st.session_state
    q = st.text_input("Suchen", placeholder="Suchen",
                      label_visibility="collapsed", key="suchtext")
    with st.container(key="filter"):
        cols = st.columns(3)
        for col, f in zip(cols, ["Alle", "Tauschen", "Kaufen"]):
            with col:
                st.button(f, key=f"flt_{f}", on_click=setze_filter, args=(f,))
    ads = abfrage(ADS_SQL + " ORDER BY a.created DESC")
    favs = meine_favs()
    treffer = []
    for a in ads:
        if s.filter == "Tauschen" and not a["tauschen"]:
            continue
        if s.filter == "Kaufen" and not a["verkaufen"]:
            continue
        if q:
            heu = " ".join([a["kat"] or "", a["uname"] or "",
                            a["beschr"] or "", modus_karte(a)]).lower()
            if q.lower() not in heu:
                continue
        treffer.append(a)
    if not treffer:
        st.markdown('<div class="leer">Noch keine Anzeigen vorhanden.<br>'
                    'Lade über „Hochladen“ die erste Anzeige hoch!</div>',
                    unsafe_allow_html=True)
        return
    for i in range(0, len(treffer), 2):
        cols = st.columns(2)
        for col, ad in zip(cols, treffer[i:i + 2]):
            with col:
                karte(ad, favs, "s")


def seite_detail():
    s = st.session_state
    ad = abfrage(ADS_SQL + " WHERE a.id=?", (s.detail_id,), eins=True)
    st.button("‹", key="back", on_click=go, args=(s.zurueck,))
    if ad is None:
        st.markdown('<div class="leer">Diese Anzeige gibt es nicht mehr.</div>',
                    unsafe_allow_html=True)
        return
    st.markdown(f"**Kategorie: {html.escape(ad['kat'])}**")
    st.markdown(f'<div class="karte" style="padding:10px">'
                f'{bild_block(ad, "clamp(240px, 50vw, 420px)")}</div>',
                unsafe_allow_html=True)
    punkte = []
    if ad["preis"]:
        punkte.append(ad["preis"])
    punkte.append(modus_detail(ad))
    punkte += beschr_zeilen(ad)
    st.markdown("<h3 class='ueb'><u>Beschreibung:</u></h3>"
                + "<br>".join("-" + html.escape(p) for p in punkte),
                unsafe_allow_html=True)
    kontakt = [ad["uname"] or "Unbekannt"]
    if ad["uklasse"]:
        kontakt.append(f"Klasse {ad['uklasse']}")
    if ad["utel"]:
        kontakt.append(ad["utel"])
    st.markdown("<h3 class='ueb'><u>Kontakt:</u></h3>"
                + "<br>".join("-" + html.escape(k) for k in kontakt),
                unsafe_allow_html=True)
    if ad["user_id"] != s.uid:
        st.button("-zum Chat-", key="zumchat", on_click=open_chat,
                  args=(ad["id"], ad["user_id"]))
    else:
        st.write("")
        st.button("Anzeige löschen", key="loeschen",
                  on_click=anzeige_loeschen, args=(ad["id"],))


def umschalten(name):
    """Schaltet Tauschen/Verkaufen um (eigene Zustandsnamen val_t / val_v)."""
    st.session_state[name] = not st.session_state[name]


def seite_upload():
    s = st.session_state
    p = mein_profil()
    if not (p["name"] or "").strip() or not (p["klasse"] or "").strip():
        st.markdown('<div class="leer">Bitte trage zuerst deinen Namen und '
                    'deine Klasse im Profil ein, damit andere dich '
                    'kontaktieren können.</div>', unsafe_allow_html=True)
        st.button("Zum Profil", key="zumprofil", type="primary",
                  on_click=go, args=("profile_edit",))
        return
    n = s.nonce
    datei = st.file_uploader("Hochladen", type=["png", "jpg", "jpeg"],
                             label_visibility="collapsed", key=f"up_{n}")
    kat = None
    sicher = 0.0
    fehler = None
    if datei is not None:
        daten = datei.getvalue()
        st.image(daten, width=150)
        try:
            kat, sicher = erkenne_kategorie(daten)
        except Exception as e:
            fehler = str(e)
    st.markdown('<div class="label">Kategorie</div>', unsafe_allow_html=True)
    if kat:
        st.markdown(f'<div class="feld">{html.escape(kat)}</div>',
                    unsafe_allow_html=True)
        st.caption(f"Von der KI erkannt ({round(sicher * 100)} % sicher)")
    else:
        st.markdown('<div class="feld leer">Kategorie</div>',
                    unsafe_allow_html=True)
        if datei is None:
            st.caption("Die Kategorie wird nach dem Hochladen automatisch "
                       "von der KI erkannt.")
    if fehler:
        st.error("Die KI konnte das Bild nicht auswerten. Prüfe, ob "
                 "„keras_model.h5“ im Repository liegt und ob Python 3.11 "
                 "eingestellt ist.")
        st.caption(fehler[:200])
    st.markdown("**Was möchtest du tun?**")
    c1, c2 = st.columns(2)
    with c1:
        st.button("Tauschen", key="m_t", icon=":material/sync:",
                  on_click=umschalten, args=("val_t",))
    with c2:
        st.button("Verkaufen", key="m_v", icon=":material/sell:",
                  on_click=umschalten, args=("val_v",))
    preis = ""
    if s.val_v:
        preis = st.text_input("Preis", placeholder="Preis, z. B. 10",
                              label_visibility="collapsed", key=f"preis_{n}")
    beschr = st.text_area("Beschreibung", placeholder="Beschreibung (optional)",
                          label_visibility="collapsed", height=110,
                          key=f"besch_{n}")
    if st.button("Veröffentlichen", type="primary", key="veroeff"):
        if datei is None:
            st.warning("Bitte lade zuerst ein Foto hoch.")
        elif kat is None:
            st.warning("Die Kategorie konnte nicht erkannt werden. "
                       "Probiere ein anderes Foto.")
        elif not (s.val_t or s.val_v):
            st.warning("Bitte wähle Tauschen und/oder Verkaufen.")
        else:
            pr = preis.strip()
            if pr and pr.replace(",", "").replace(".", "").isdigit():
                pr += "€"
            ausfuehren(
                "INSERT INTO ads(user_id, kat, tauschen, verkaufen, preis, "
                "beschr, bild, created) VALUES (?,?,?,?,?,?,?,?)",
                (s.uid, kat, int(s.val_t), int(s.val_v), pr, beschr.strip(),
                 bild_verkleinern(datei.getvalue()), time.time()))
            s.nonce += 1
            s.val_t = True
            s.val_v = False
            s.page = "success"
            st.rerun()


def seite_erfolg():
    st.markdown(f'<div class="erfolg">{HAKEN_HTML}<br>'
                'Erfolgreich veröffentlicht!</div>', unsafe_allow_html=True)
    time.sleep(2)
    go("start")
    st.rerun()


def seite_chatliste():
    s = st.session_state
    q = st.text_input("Suchen", placeholder="Suchen",
                      label_visibility="collapsed", key="chatsuche")
    rows = abfrage(
        "SELECT ad_id, CASE WHEN sender=? THEN receiver ELSE sender END "
        "AS partner, MAX(ts) AS letzte FROM messages "
        "WHERE sender=? OR receiver=? GROUP BY ad_id, 2 ORDER BY letzte DESC",
        (s.uid, s.uid, s.uid))
    if not rows:
        st.markdown('<div class="leer">Noch keine Chats vorhanden.<br>'
                    'Öffne eine Anzeige und tippe auf „zum Chat“.</div>',
                    unsafe_allow_html=True)
        return
    for r in rows:
        u = abfrage("SELECT * FROM users WHERE id=?", (r["partner"],), eins=True)
        ad = abfrage("SELECT kat, bild FROM ads WHERE id=?", (r["ad_id"],),
                     eins=True)
        name = (u["name"] if u and u["name"] else "Unbekannt")
        if q and q.lower() not in name.lower():
            continue
        kat = ad["kat"] if ad else "–"
        mini = (f'<img src="{data_uri(ad["bild"])}">'
                if ad and ad["bild"] else "")
        with st.container(key=f"box_c_{r['ad_id']}_{r['partner']}"):
            st.markdown(
                f'<div class="zeile"><div class="bild" style="width:70px">'
                f'{avatar_html(u["bild"] if u else None, 46)}</div>'
                f'<div class="info" style="font-size:18px">'
                f'{html.escape(name)}</div><div class="kat">{mini}'
                f'<span>{html.escape(kurz(kat, 9))}</span></div></div>',
                unsafe_allow_html=True)
            st.button("Öffnen", key=f"open_c_{r['ad_id']}_{r['partner']}",
                      on_click=open_chat, args=(r["ad_id"], r["partner"]))


@st.fragment(run_every=5)
def nachrichten_anzeigen(ad_id, partner):
    uid = st.session_state.uid
    msgs = abfrage(
        "SELECT * FROM messages WHERE ad_id=? AND ((sender=? AND receiver=?) "
        "OR (sender=? AND receiver=?)) ORDER BY ts, id",
        (ad_id, uid, partner, partner, uid))
    if not msgs:
        st.markdown('<div class="leer">Schreibe die erste Nachricht!</div>',
                    unsafe_allow_html=True)
        return
    st.markdown("".join(
        f'<div class="blase {"me" if m["sender"] == uid else "them"}">'
        f'{html.escape(m["text"]).replace(chr(10), "<br>")}</div>'
        for m in msgs), unsafe_allow_html=True)


def seite_chat():
    s = st.session_state
    u = abfrage("SELECT * FROM users WHERE id=?", (s.chat_partner,), eins=True)
    name = u["name"] if u and u["name"] else "Unbekannt"
    c1, c2, c3 = st.columns([1, 4, 1])
    with c1:
        st.button("‹", key="chatzurueck", on_click=go, args=("chat",))
    with c2:
        st.markdown(f"<h3 style='text-align:center;margin:0'>"
                    f"{html.escape(name)}</h3>", unsafe_allow_html=True)
    with c3:
        st.markdown(f"<div style='text-align:right'>"
                    f"{avatar_html(u['bild'] if u else None, 40)}</div>",
                    unsafe_allow_html=True)
    st.markdown("<hr style='margin:4px 0;border-top:2px solid #000'>",
                unsafe_allow_html=True)
    nachrichten_anzeigen(s.chat_ad, s.chat_partner)
    with st.container(key="chatbar"):
        with st.form("chatform", clear_on_submit=True, border=False):
            a, b = st.columns([4, 2])
            with a:
                text = st.text_input("Nachricht", placeholder="Nachricht",
                                     label_visibility="collapsed")
            with b:
                ok = st.form_submit_button("Senden")
    if ok and text.strip():
        ausfuehren("INSERT INTO messages(ad_id, sender, receiver, text, ts) "
                   "VALUES (?,?,?,?,?)",
                   (s.chat_ad, s.uid, s.chat_partner, text.strip(), time.time()))
        st.rerun()


def profil_zeile(ad, mit_herz):
    zeilen = [modus_karte(ad)]
    if ad["preis"]:
        zeilen.append(ad["preis"])
    zeilen += beschr_zeilen(ad)
    text = "<br>".join("-" + html.escape(kurz(z)) for z in zeilen[:3])
    bild = f'<img class="f" src="{data_uri(ad["bild"])}">' if ad["bild"] else ""
    with st.container(key=f"box_p_{mit_herz}_{ad['id']}"):
        st.markdown(
            f'<div class="zeile"><div class="bild">{bild}</div>'
            f'<div class="info"><div>{text}</div></div>'
            f'<div class="mehr">···</div></div>', unsafe_allow_html=True)
        st.button("Öffnen", key=f"open_p_{mit_herz}_{ad['id']}",
                  on_click=open_detail, args=(ad["id"], "profile"))
        if mit_herz:
            st.button("Favorit entfernen", key=f"heartr_p_{ad['id']}",
                      on_click=toggle_fav, args=(ad["id"],))


def setze_tab(t):
    st.session_state.profile_tab = t


def seite_profil():
    s = st.session_state
    p = mein_profil()
    st.markdown(f'<div style="display:flex;justify-content:center">'
                f'{avatar_html(p["bild"], 150)}</div>', unsafe_allow_html=True)
    st.button("-ändern-", key="aendern", on_click=go, args=("profile_edit",))
    name = p["name"] or "Dein Name"
    klasse = f"Klasse {p['klasse']}" if p["klasse"] else "Deine Klasse"
    st.markdown(f"<div style='text-align:center'><b style='font-size:24px'>"
                f"{html.escape(name)}</b><br>{html.escape(klasse)}</div>",
                unsafe_allow_html=True)
    st.write("")
    with st.container(key="tabs"):
        c1, c2 = st.columns(2)
        with c1:
            st.button("meine Anzeigen", key="tab_a", on_click=setze_tab,
                      args=("meine Anzeigen",))
        with c2:
            st.button("Favoriten", key="tab_f", on_click=setze_tab,
                      args=("Favoriten",))
    if s.profile_tab == "meine Anzeigen":
        liste = abfrage(ADS_SQL + " WHERE a.user_id=? ORDER BY a.created DESC",
                        (s.uid,))
        if not liste:
            st.markdown('<div class="leer">Du hast noch keine Anzeigen '
                        'hochgeladen.</div>', unsafe_allow_html=True)
        for a in liste:
            profil_zeile(a, False)
    else:
        liste = abfrage(ADS_SQL + " JOIN favs f ON f.ad_id = a.id "
                        "WHERE f.user_id=? ORDER BY a.created DESC", (s.uid,))
        if not liste:
            st.markdown('<div class="leer">Du hast noch keine Favoriten.<br>'
                        'Tippe bei einer Anzeige auf das Herz.</div>',
                        unsafe_allow_html=True)
        for a in liste:
            profil_zeile(a, True)


def seite_profil_bearbeiten():
    s = st.session_state
    p = mein_profil()
    st.markdown('<div class="label">Name</div>', unsafe_allow_html=True)
    name = st.text_input("Name", p["name"] or "", label_visibility="collapsed")
    st.markdown('<div class="label">Klasse</div>', unsafe_allow_html=True)
    klasse = st.text_input("Klasse", p["klasse"] or "",
                           label_visibility="collapsed")
    st.markdown('<div class="label">Profilbild</div>', unsafe_allow_html=True)
    bild = st.file_uploader("Hochladen", type=["png", "jpg", "jpeg"],
                            label_visibility="collapsed", key="pbild")
    st.markdown('<div class="label">Telefonnummer</div>',
                unsafe_allow_html=True)
    tel = st.text_input("Telefonnummer", p["tel"] or "",
                        label_visibility="collapsed")
    st.markdown('<div class="label">E-Mail</div>', unsafe_allow_html=True)
    mail = st.text_input("E-Mail", p["mail"] or "",
                         label_visibility="collapsed")
    st.caption("Name, Klasse und Telefonnummer sehen alle, die eine deiner "
               "Anzeigen öffnen.")
    if st.button("Speichern", type="primary", key="speichern"):
        ausfuehren("UPDATE users SET name=?, klasse=?, tel=?, mail=? WHERE id=?",
                   (name.strip(), klasse.strip(), tel.strip(), mail.strip(),
                    s.uid))
        if bild is not None:
            ausfuehren("UPDATE users SET bild=? WHERE id=?",
                       (bild_verkleinern(bild.getvalue(), 400), s.uid))
        go("profile")
        st.rerun()


# ------------------------------------------------------------
# Programmstart
# ------------------------------------------------------------
init()
css()
topbar()
navbar()

SEITEN = {"start": seite_start, "search": seite_suche,
          "detail": seite_detail, "upload": seite_upload,
          "success": seite_erfolg, "chat": seite_chatliste,
          "chatdetail": seite_chat, "profile": seite_profil,
          "profile_edit": seite_profil_bearbeiten}

SEITEN[st.session_state.page]()
