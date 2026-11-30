#!/usr/bin/env python3
"""
Tech & Auto Daily Digest, versione 2.3 (GitHub Actions)

Novità rispetto alla 1.x:
  - temi tarati sul lavoro di Mic (elettrificazione, tecnologia HV, mercato e reti,
    strategie dei costruttori, ADAS, AI)
  - filtro locale per parole chiave PRIMA di Groq: a Groq arrivano solo articoli in tema
  - fino a 8 articoli per fonte (prima 2) e testo più lungo, ripulito dall'HTML
  - nessuna quota obbligatoria per area, soglia minima di punteggio applicata nel codice
  - Groq riceve un numero (id) al posto dell'URL: l'URL viene ricollegato qui,
    così non può essere inventato o storpiato
  - controllo del budget di token per restare nel limite gratuito di Groq

Le chiavi API arrivano dai GitHub Secrets.
"""

import html
import json
import os
import re
from datetime import datetime, timezone, timedelta

import feedparser
import pytz
import resend
from groq import Groq

# ─────────────────────────────────────────────
# CONFIGURAZIONE
# ─────────────────────────────────────────────
GROQ_API_KEY   = os.environ.get("GROQ_API_KEY", "")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
TO_EMAIL       = os.environ.get("TO_EMAIL", "")
FROM_EMAIL     = "onboarding@resend.dev"
TIMEZONE       = "Europe/Rome"
SOURCES_FILE   = "sources.json"
SENT_URLS_FILE = "sent_urls.json"

GROQ_MODEL          = "openai/gpt-oss-120b"
ARTICLES_PER_FEED   = 8      # articoli letti da ogni feed (prima erano 2)
HOURS_BACK          = 24     # finestra temporale
SUMMARY_CHARS       = 260    # caratteri di testo passati a Groq per articolo (prima 80)
MAX_ARTICLES_TO_AI  = 40     # tetto di articoli inviati a Groq
INPUT_TOKEN_BUDGET  = 4500   # stima prudente: input + MAX_OUTPUT_TOKENS < 8.000 token/minuto
MAX_OUTPUT_TOKENS   = 2500
MAX_NEWS            = 12     # massimo notizie nella mail
MIN_SCORE           = 7      # sotto questo voto la notizia viene scartata
AULA_MIN_SCORE      = 8      # il segnale "Da portare in aula" solo da questo voto in su
AULA_MAX            = 3      # e al massimo su 3 notizie per mail

# ─────────────────────────────────────────────
# AREE (nell'ordine in cui compaiono nella mail)
# ─────────────────────────────────────────────
AREAS = {
    "Auto elettrificate":                 "🔋",
    "Batterie, ricarica e tecnologia HV": "⚡",
    "Mercato Italia e reti":              "📊",
    "Costruttori e nuovi modelli":          "🏭",
    "ADAS e guida autonoma":              "🧭",
    "Intelligenza artificiale":           "🤖",
}

# ─────────────────────────────────────────────
# FILTRO LOCALE PER PAROLE CHIAVE
# Le parole in minuscolo cercano anche l'inizio di parola ("batteri" trova
# batteria e batterie). Le sigle in MAIUSCOLO sono cercate esatte e rispettando
# le maiuscole, così "AI" non scatta sulla preposizione "ai".
# ─────────────────────────────────────────────
THEMES = {
    "Auto elettrificate": (3, [
        "elettric", "ibrid", "plug-in", "plug in", "full hybrid", "mild hybrid",
        "range extender", "zero emission", "electric", "hybrid", "electrified",
        "BEV", "PHEV", "HEV", "MHEV", "EREV", "EV", "EVs",
    ]),
    "Batterie, ricarica e tecnologia HV": (3, [
        "batteri", "battery", "batteries", "celle$", "battery cell", "gigafactory",
        "ricaric", "colonnin", "wallbox", "charging", "charger", "supercharger",
        "megawatt", "stato solido", "solid-state", "solid state", "sodio", "sodium",
        "alta tensione", "high voltage", "high-voltage", "800 volt", "800v",
        "inverter", "pompa di calore", "heat pump", "litio", "lithium",
        "LFP", "NMC", "V2G", "HV", "kWh",
    ]),
    "Mercato Italia e reti": (3, [
        "immatricolazion", "registrations", "mercato auto", "mercato italiano",
        "UNRAE", "ANFIA", "Federauto", "AsConAuto", "Dataforce", "Motus-E",
        "incentiv", "ecobonus", "bonus auto", "prezz", "listino$", "listini$",
        "concessionar", "dealer", "rete di vendita", "rete vendita", "reti ufficiali",
        "post vendita", "post-vendita", "postvendita", "aftersales", "after sales",
        "after-sales", "officin", "ricambi", "assistenza", "garanzia", "richiam",
        "recall", "contratto di agenzia", "agency model", "noleggio", "flotte",
        "fleet", "auto usat", "mercato dell'usato", "used car",
    ]),
    "Costruttori e nuovi modelli": (2, [
        "strategi", "piano industriale", "stabiliment", "plant", "factory",
        "produzione", "prodott", "produrr", "production", "alleanza", "joint venture", "acquisizion",
        "acquisition", "accordo", "partnership", "dazi", "tariff", "licenziament",
        "layoff", "esuberi", "utile netto", "utili netti", "ricavi", "trimestr", "profit", "revenue",
        "quota di mercato", "market share", "arriva in italia", "debutta in italia",
        "nuovo marchio", "Euro 7", "CO2", "green deal", "multe", "CEO",
    ]),
    "ADAS e guida autonoma": (3, [
        "guida autonoma", "self-driving", "autonomous", "driverless", "robotaxi",
        "assistenza alla guida", "livello 2", "livello 3", "level 2", "level 3",
        "lidar", "frenata automatica", "cruise control adattivo", "mantenimento corsia",
        "autopilot", "waymo", "ADAS", "FSD", "NOA",
    ]),
    "Intelligenza artificiale": (3, [
        "intelligenza artificiale", "artificial intelligence", "machine learning",
        "chatgpt", "openai", "anthropic", "claude", "gemini", "copilot",
        "generativa", "generative", "chatbot", "agentic", "nvidia",
        "AI", "IA", "LLM", "LLMs",
    ]),
}

# Marchi venduti in Italia ed Europa: valgono 1 punto e indicano "costruttori"
BRANDS = [
    "abarth", "alfa romeo", "alpine", "aston martin", "audi$", "bentley", "bmw",
    "byd", "chery", "citroën", "citroen", "cupra", "dacia", "dr automobiles",
    "ds automobiles", "ferrari", "fiat$", "ford$", "gac$", "geely", "honda",
    "hyundai", "ineos", "jaecoo", "jeep", "kgm$", "kia$", "lamborghini",
    "lancia ypsilon", "lancia gamma", "lancia delta", "land rover", "leapmotor", "lexus", "lotus", "lynk", "maserati",
    "mazda", "mercedes", "mg motor", "mini$", "mitsubishi", "nissan", "omoda",
    "opel", "peugeot", "polestar", "porsche", "renault", "seat$", "skoda",
    "smart$", "stellantis", "subaru", "suzuki", "tesla", "toyota", "volkswagen",
    "volvo", "xpeng", "zeekr", "renault group", "volkswagen group",
    "MG", "VW", "JLR",
]

# Se compare una di queste, l'articolo viene scartato subito
EXCLUDE = [
    "formula 1", "formula uno", "gran premio", "grand prix", "GP", "motogp", "superbike", "nascar",
    "indycar", "dakar", "rally$", "F1", "WEC", "black friday", "cyber monday",
    "migliori offerte", "offerta del giorno", "codice sconto", "coupon",
    "nautica", "imbarcazion", "yacht", "barca$", "barche$", "bitcoin", "crypto",
    "oroscopo", "monopattin", "e-bike", "bicicl", "motocicl", "motorcycle",
    "moto$", "scooter", "videogioc", "videogame", "serie tv", "netflix",
]


def _compile(term):
    """Sigle in MAIUSCOLO: parola intera, maiuscole rispettate ("AI" non trova "ai").
    Parole che finiscono con $: parola intera ("moto$" non trova "motore").
    Altre parole: inizio di parola ("batteri" trova batteria e batterie)."""
    if term.upper() == term and re.search("[A-Z]", term):
        return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])")
    if term.endswith("$"):
        return re.compile(r"(?<![a-zàèéìòù0-9])" + re.escape(term[:-1]) + r"(?![a-zàèéìòù0-9])",
                          re.IGNORECASE)
    return re.compile(r"(?<![a-zàèéìòù0-9])" + re.escape(term), re.IGNORECASE)


THEME_PATTERNS = {
    area: (weight, [_compile(t) for t in terms]) for area, (weight, terms) in THEMES.items()
}
BRAND_PATTERNS = [_compile(b) for b in BRANDS]
EXCLUDE_PATTERNS = [_compile(e) for e in EXCLUDE]


def relevance(text):
    """Restituisce (punteggio locale, temi trovati, escluso?)."""
    if any(p.search(text) for p in EXCLUDE_PATTERNS):
        return 0, [], True
    score = 0
    themes = []
    for area, (weight, patterns) in THEME_PATTERNS.items():
        hits = sum(1 for p in patterns if p.search(text))
        if hits:
            score += weight + min(hits - 1, 2)   # più parole dello stesso tema, poco bonus
            themes.append(area)
    if any(p.search(text) for p in BRAND_PATTERNS):
        # un marchio da solo fa entrare l'articolo, ma con priorità bassa
        score += 1
        themes.append("marchio")
    return score, themes, False


def clean_text(raw):
    """Toglie HTML, entità e spazi in eccesso dal riassunto del feed."""
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def estimate_tokens(text):
    # stima prudente: circa 3,2 caratteri per token tra italiano e inglese
    return int(len(text) / 3.2) + 1


# ─────────────────────────────────────────────
# MEMORIA ARTICOLI GIÀ INVIATI
# ─────────────────────────────────────────────
def load_sources():
    with open(SOURCES_FILE, "r", encoding="utf-8") as f:
        return json.load(f)["sources"]


def load_sent_urls():
    if os.path.exists(SENT_URLS_FILE):
        with open(SENT_URLS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        filtered = {u: d for u, d in data.items() if d >= cutoff}
        print(f"  🧠 Memoria: {len(filtered)} URL già inviati negli ultimi 7 giorni")
        return filtered
    print("  🧠 Memoria: nessun file trovato, parto da zero")
    return {}


def save_sent_urls(sent_urls, new_urls):
    today = datetime.now(timezone.utc).isoformat()
    for url in new_urls:
        if url:
            sent_urls[url] = today
    with open(SENT_URLS_FILE, "w", encoding="utf-8") as f:
        json.dump(sent_urls, f, indent=2, ensure_ascii=False)
    print(f"  💾 Memoria aggiornata: {len(sent_urls)} URL totali salvati")


# ─────────────────────────────────────────────
# LETTURA FEED E FILTRO
# ─────────────────────────────────────────────
def fetch_articles(sources, sent_urls):
    cutoff = datetime.now(timezone.utc) - timedelta(hours=HOURS_BACK)
    articles, seen = [], set()
    stats = {"letti": 0, "gia_inviati": 0, "vecchi": 0, "esclusi": 0, "fuori_tema": 0}

    for _group, source_list in sources.items():
        for source in source_list:
            try:
                feed = feedparser.parse(source["rss"])
                if not feed.entries:
                    print(f"  ⚠️  Nessun articolo da {source['name']} (feed vuoto o non raggiungibile)")
                    continue
                for entry in feed.entries[:ARTICLES_PER_FEED]:
                    stats["letti"] += 1
                    url = entry.get("link", "")
                    title = clean_text(entry.get("title", ""))
                    if not url or url in seen:
                        continue
                    seen.add(url)
                    if url in sent_urls:
                        stats["gia_inviati"] += 1
                        continue

                    published = None
                    for key in ("published_parsed", "updated_parsed"):
                        if entry.get(key):
                            published = datetime(*entry[key][:6], tzinfo=timezone.utc)
                            break
                    if published is not None and published < cutoff:
                        stats["vecchi"] += 1
                        continue

                    summary = clean_text(entry.get("summary", ""))
                    if summary.startswith(title):
                        summary = summary[len(title):].strip()
                    summary = summary[:SUMMARY_CHARS]

                    score, themes, excluded = relevance(f"{title} {summary}")
                    if excluded:
                        stats["esclusi"] += 1
                        continue
                    if score == 0:
                        stats["fuori_tema"] += 1
                        continue

                    articles.append({
                        "source": source["name"],
                        "lingua": source.get("lingua", "EN"),
                        "title": title,
                        "summary": summary,
                        "url": url,
                        "published": published,
                        "local_score": score,
                        "themes": themes,
                    })
            except Exception as e:  # una fonte rotta non deve fermare il digest
                print(f"  ⚠️  Errore RSS {source['name']}: {e}")

    print(f"  📥 Letti {stats['letti']} | già inviati {stats['gia_inviati']} | "
          f"più vecchi di {HOURS_BACK}h {stats['vecchi']} | esclusi {stats['esclusi']} | "
          f"fuori tema {stats['fuori_tema']} | in tema {len(articles)}")

    # Ordina per pertinenza, poi per freschezza
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    articles.sort(key=lambda a: (a["local_score"], a["published"] or epoch), reverse=True)
    return articles


# ─────────────────────────────────────────────
# ANALISI CON GROQ
# ─────────────────────────────────────────────
ANALYSIS_PROMPT = """Sei il redattore della rassegna stampa personale di un formatore e consulente automotive italiano.
Lavora con concessionari, reti ufficiali di vendita e post vendita e filiali italiane dei costruttori; tiene corsi tecnici e commerciali, soprattutto su auto elettrificate e alta tensione.

TEMI CHE GLI INTERESSANO (sono anche le aree da assegnare):
- "Auto elettrificate": SOLO autovetture e veicoli commerciali leggeri BEV, PHEV, HEV, MHEV, EREV: nuovi modelli, dati tecnici, prezzi.
- "Batterie, ricarica e tecnologia HV": batterie e celle, chimiche, ricarica e infrastruttura (anche per mezzi pesanti), architetture 800 V, sicurezza alta tensione, nuove tecnologie HV.
- "Mercato Italia e reti": immatricolazioni, prezzi, incentivi, concessionari, post vendita, officine, ricambi, richiami, contratti di agenzia, flotte e noleggio. Priorità a Italia ed Europa.
- "Costruttori e nuovi modelli": piani, stabilimenti, alleanze, dazi, normative, risultati economici dei marchi presenti in Italia ed Europa; lanci, prezzi e prove di modelli NON elettrificati in arrivo in Italia o in Europa.
- "ADAS e guida autonoma": sistemi di assistenza alla guida, livelli di automazione, robotaxi, normative.
- "Intelligenza artificiale": AI applicata all'automotive e alle aziende in generale, nuovi modelli e strumenti con impatto concreto sul lavoro.

PROVE SU STRADA: tienile solo se riguardano un modello nuovo o aggiornato da poco E riportano dati concreti (consumi, autonomia, tempi di ricarica, prestazioni, prezzi). Prove di modelli già noti o prove solo descrittive: scartale. Una prova va nell'area del modello (elettrificato o no), non in "Mercato Italia e reti".

COSA NON GLI INTERESSA: autobus, camion e mezzi pesanti come veicoli (forniture, consegne, ordini di flotte: scartali; se la notizia riguarda batterie o ricarica va in "Batterie, ricarica e tecnologia HV"), sport motoristico, auto d'epoca e storia, curiosità, gossip, offerte commerciali, eventi e tour promozionali di aziende, accumuli di energia per la rete elettrica e impianti fotovoltaici o eolici, cronaca locale USA, notizie solo per il mercato nordamericano o cinese senza effetti sull'Europa.

COME VALUTARE (score da 1 a 10):
- 9-10: notizia che cambia qualcosa per il mercato italiano/europeo o per le reti, oppure dato tecnico forte da portare in aula.
- 7-8: notizia utile e concreta su uno dei temi.
- 6 o meno: debole, ripetitiva, fuori tema o solo curiosa.
Penalizza rumor senza fonte, comunicati promozionali, titoli acchiappaclic.

REGOLE:
1. Restituisci SOLO notizie con score 7 o superiore. Meglio poche notizie buone che tante deboli: se ne trovi solo 4 valide, restituiscine 4. Massimo {max_news}.
2. Nessuna quota per area: se un'area oggi non ha notizie valide, lasciala vuota.
3. Se due articoli raccontano lo stesso fatto, tieni solo il migliore.
4. Il riassunto deve usare SOLO le informazioni presenti nel titolo e nel testo forniti. Non aggiungere fatti, numeri, nomi o ruoli che non compaiono. Se il testo è scarno, scrivi un riassunto breve e prudente.
5. "aula": true è un'ECCEZIONE, al massimo 2 o 3 notizie al giorno. Solo se la notizia contiene un dato preciso e verificabile (numero tecnico, quota di mercato, prezzo, norma) che un formatore mostrerebbe in una slide a venditori o tecnici di concessionaria. Un lancio di modello, un sondaggio o una dichiarazione di principio NON bastano: in quel caso "aula": false.
6. "title_it" va SEMPRE scritto in italiano: se il titolo originale è in inglese, traducilo. Mai copiare un titolo inglese.
7. Titoli e riassunti in italiano chiaro, senza trattini dentro le frasi.
8. "sintesi": da 4 a 5 frasi brevi (una per riga, massimo 25 parole ciascuna) sulle notizie più importanti TRA QUELLE CHE HAI SELEZIONATO, dalla più importante. Ogni frase dice il fatto e il dato chiave, senza commenti e senza fatti nuovi. Se le notizie selezionate sono meno di 4, una frase per notizia.

Restituisci SOLO un JSON valido, senza testo prima o dopo:
{{"sintesi": ["Prima frase sul fatto più importante.", "Seconda frase."], "news": [{{"id": 3, "score": 8, "area": "Auto elettrificate", "aula": false, "title_it": "Titolo in italiano, massimo 12 parole", "summary_it": "Due frasi di sintesi in italiano."}}]}}
"""


def format_articles(articles):
    lines = []
    for i, a in enumerate(articles, 1):
        date = a["published"].strftime("%d/%m %H:%M") if a["published"] else "senza data"
        hint = ", ".join(a["themes"])
        lines.append(f"[{i}] ({a['source']}, {a['lingua']}, {date}) temi: {hint}\n"
                     f"TITOLO: {a['title']}\nTESTO: {a['summary'] or '(nessun testo nel feed)'}")
    return "\n\n".join(lines)


def build_prompt(articles):
    return ANALYSIS_PROMPT.format(max_news=MAX_NEWS) + "\n\nARTICOLI:\n\n" + format_articles(articles)


def fit_budget(articles):
    """Tiene i più pertinenti finché la richiesta resta sotto il budget di token."""
    selected = articles[:MAX_ARTICLES_TO_AI]
    while selected and estimate_tokens(build_prompt(selected)) > INPUT_TOKEN_BUDGET:
        selected = selected[:-1]
    return selected


def call_groq(articles):
    client = Groq(api_key=GROQ_API_KEY)
    prompt = build_prompt(articles)
    print(f"  🤖 Invio a Groq {len(articles)} articoli (circa {estimate_tokens(prompt)} token in ingresso)")
    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {"role": "system", "content": "Rispondi esclusivamente con JSON valido."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
        max_tokens=MAX_OUTPUT_TOKENS,
        reasoning_effort="low",
        response_format={"type": "json_object"},
    )
    raw = (response.choices[0].message.content or "").strip()
    if not raw:
        raise RuntimeError(f"Risposta vuota da Groq (motivo: {response.choices[0].finish_reason})")
    match = re.search(r"\{.*\}", re.sub(r"```json|```", "", raw), re.DOTALL)
    return json.loads(match.group(0) if match else raw)


def analyze_with_groq(articles):
    batch = fit_budget(articles)
    if not batch:
        return [], []
    try:
        result = call_groq(batch)
    except Exception as e:
        # tipicamente: richiesta troppo grande o limite al minuto. Riprovo con metà articoli.
        print(f"  ⚠️  Primo tentativo fallito ({e}). Riprovo con metà degli articoli.")
        batch = batch[: max(1, len(batch) // 2)]
        result = call_groq(batch)
    raw_news = result.get("news", []) if isinstance(result, dict) else []
    sintesi = result.get("sintesi", []) if isinstance(result, dict) else []
    if isinstance(sintesi, str):
        sintesi = [r.strip(" -•") for r in sintesi.split("\n")]
    sintesi = [str(r).strip() for r in sintesi if str(r).strip()][:5]

    news, used = [], set()
    for item in raw_news:
        try:
            idx = int(item.get("id")) - 1
            score = int(item.get("score", 0))
        except (TypeError, ValueError):
            continue
        if not (0 <= idx < len(batch)) or idx in used or score < MIN_SCORE:
            continue
        used.add(idx)
        src = batch[idx]
        area = item.get("area") if item.get("area") in AREAS else (
            src["themes"][0] if src["themes"] and src["themes"][0] in AREAS else "Costruttori e nuovi modelli")
        news.append({
            "score": min(score, 10),
            "area": area,
            "emoji": AREAS[area],
            "aula": bool(item.get("aula")),
            "title_it": item.get("title_it") or src["title"],
            "title_orig": src["title"],
            "summary_it": item.get("summary_it", ""),
            "source": src["source"],
            "url": src["url"],
        })

    # Prima le migliori, poi raggruppate per area nell'ordine della mail
    news = sorted(news, key=lambda n: n["score"], reverse=True)[:MAX_NEWS]

    # "Da portare in aula": solo voti alti e al massimo AULA_MAX notizie
    aula_count = 0
    for n in news:
        if n["aula"] and n["score"] >= AULA_MIN_SCORE and aula_count < AULA_MAX:
            aula_count += 1
        else:
            n["aula"] = False
    order = list(AREAS)
    news.sort(key=lambda n: (order.index(n["area"]), -n["score"]))

    print(f"  ✅ Notizie selezionate: {len(news)} (soglia {MIN_SCORE})")
    for area in order:
        count = sum(1 for n in news if n["area"] == area)
        if count:
            print(f"     {AREAS[area]} {area}: {count}")
    if not news:
        sintesi = []
    return news, sintesi


# ─────────────────────────────────────────────
# EMAIL
# ─────────────────────────────────────────────
MONTHS_IT = ["", "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio",
             "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre"]
WEEKDAYS_IT = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]


def score_to_color(score):
    return "#16a34a" if score >= 9 else "#d97706"


def esc(text):
    return html.escape(text or "", quote=True)


def build_email_html(news, sintesi=None):
    now = datetime.now(pytz.timezone(TIMEZONE))
    date_str = f"{WEEKDAYS_IT[now.weekday()]}, {now.day} {MONTHS_IT[now.month]} {now.year}"

    if news:
        rows = ""
        for item in news:
            aula = ('&nbsp;&nbsp;<span style="display:inline-block;background:#1e3a5f;color:#fff;'
                    'font-size:11px;font-weight:700;border-radius:20px;padding:2px 9px;'
                    'vertical-align:middle;">📚 Da portare in aula</span>') if item["aula"] else ""
            orig = ""
            if item["title_orig"].strip().lower() != item["title_it"].strip().lower():
                orig = ('<tr><td style="padding-top:3px;font-size:12px;color:#9ca3af;font-style:italic;">'
                        f'Titolo originale: {esc(item["title_orig"])}</td></tr>')
            rows += f"""
        <tr><td style="padding:20px 0;border-bottom:1px solid #e5e7eb;">
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr><td>
              <span style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.08em;color:#6b7280;">{item['emoji']} {esc(item['area'])}</span>
              &nbsp;&nbsp;<span style="display:inline-block;background:{score_to_color(item['score'])};color:#fff;font-size:11px;font-weight:700;border-radius:20px;padding:2px 9px;vertical-align:middle;">{item['score']}/10</span>{aula}
            </td></tr>
            <tr><td style="padding-top:8px;">
              <a href="{esc(item['url'])}" style="font-size:17px;font-weight:700;color:#111827;text-decoration:none;line-height:1.4;">{esc(item['title_it'])}</a>
            </td></tr>
            {orig}
            <tr><td style="padding-top:10px;font-size:14px;color:#374151;line-height:1.6;">{esc(item['summary_it'])}</td></tr>
            <tr><td style="padding-top:10px;">
              <a href="{esc(item['url'])}" style="font-size:12px;color:#4f46e5;font-weight:600;text-decoration:none;">Leggi su {esc(item['source'])} →</a>
            </td></tr>
          </table>
        </td></tr>"""
    else:
        rows = """
        <tr><td style="padding:28px 0;font-size:14px;color:#374151;line-height:1.6;">
          Oggi nessuna notizia ha superato la soglia di qualità. Meglio niente che riempitivi.
        </td></tr>"""

    box = ""
    if sintesi:
        righe = "".join(f'<li style="margin:0 0 6px;">{esc(r)}</li>' for r in sintesi)
        box = f"""<tr><td style="padding:24px 36px 4px;">
          <div style="background:#eef2ff;border-left:4px solid #4f46e5;border-radius:8px;padding:16px 20px;">
            <p style="margin:0 0 8px;font-size:12px;font-weight:700;color:#4f46e5;text-transform:uppercase;letter-spacing:0.08em;">In breve</p>
            <ul style="margin:0;padding-left:18px;font-size:14px;color:#1f2937;line-height:1.55;">{righe}</ul>
          </div>
        </td></tr>"""

    return f"""<!DOCTYPE html>
<html lang="it"><head><meta charset="UTF-8"/></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:'Helvetica Neue',Arial,sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" bgcolor="#f3f4f6">
    <tr><td align="center" style="padding:32px 16px;">
      <table width="620" cellpadding="0" cellspacing="0" style="max-width:620px;background:#fff;border-radius:12px;box-shadow:0 1px 4px rgba(0,0,0,0.07);overflow:hidden;">
        <tr><td style="background:linear-gradient(135deg,#111827 0%,#1e3a5f 100%);padding:32px 36px;">
          <p style="margin:0;font-size:11px;font-weight:700;color:#6b7280;letter-spacing:0.12em;text-transform:uppercase;">Daily Digest</p>
          <h1 style="margin:8px 0 0;font-size:24px;font-weight:800;color:#fff;">Tech &amp; Auto Brief</h1>
          <p style="margin:6px 0 0;font-size:14px;color:#9ca3af;">{date_str} &nbsp;·&nbsp; {len(news)} notizie selezionate</p>
        </td></tr>
        <tr><td style="background:#f9fafb;padding:12px 36px;border-bottom:1px solid #e5e7eb;">
          <span style="font-size:11px;color:#6b7280;">Score: &nbsp;</span>
          <span style="font-size:11px;font-weight:700;color:#16a34a;">● 9–10 Alta</span> &nbsp;&nbsp;
          <span style="font-size:11px;font-weight:700;color:#d97706;">● 7–8 Utile</span>
        </td></tr>
        {box}
        <tr><td style="padding:8px 36px 0;">
          <table width="100%" cellpadding="0" cellspacing="0">{rows}</table>
        </td></tr>
        <tr><td style="padding:24px 36px;background:#f9fafb;border-top:1px solid #e5e7eb;text-align:center;">
          <p style="margin:0;font-size:11px;color:#9ca3af;">Riassunti generati da Groq AI sul testo del feed, non sull'articolo completo: verifica sempre la fonte prima di usarli in aula.</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""


def send_email(html_body, num_news):
    now = datetime.now(pytz.timezone(TIMEZONE))
    date_str = f"{now.day} {MONTHS_IT[now.month]} {now.year}"
    resend.api_key = RESEND_API_KEY
    response = resend.Emails.send({
        "from": FROM_EMAIL,
        "to": [TO_EMAIL],
        "subject": f"📰 Tech & Auto Digest, {date_str} ({num_news} notizie)",
        "html": html_body,
    })
    print(f"  ✅ Email inviata [id: {response['id']}]")


def main():
    print("=" * 50)
    print("  Tech & Auto Daily Digest 2.3")
    print(f"  {datetime.now(pytz.timezone(TIMEZONE)).strftime('%d/%m/%Y %H:%M')} Europe/Rome")
    print("=" * 50)

    sent_urls = load_sent_urls()

    print("\n[1/3] Lettura feed RSS e filtro per temi...")
    articles = fetch_articles(load_sources(), sent_urls)

    print("\n[2/3] Selezione con Groq AI...")
    news, sintesi = analyze_with_groq(articles)

    print("\n[3/3] Invio email...")
    send_email(build_email_html(news, sintesi), len(news))
    save_sent_urls(sent_urls, [n["url"] for n in news])

    print("\n  ✅ Tutto completato con successo!")


if __name__ == "__main__":
    main()
