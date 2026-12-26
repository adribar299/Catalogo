#!/usr/bin/env python3
"""
Recorre catálogos online de tiendas y clasifica cada producto en:
  ROPA (vestidos, camisas, blusas y remeras, chaquetas, deportivos, jeans),
  CALZADO o ACCESORIOS.

Uso:
    pip install requests beautifulsoup4
    python catalogo_tiendas.py https://tienda1.com https://tienda2.com
    python catalogo_tiendas.py -f tiendas.txt -o resultado.csv

Estrategia por tienda (se prueba en este orden):
  1. Shopify: /products.json
  1b. VTEX: /api/catalog_system/pub/products/search (muy usado en Uruguay)
  1c. HTML: recorre categorías y paginación (Fenicio, Salesforce, otros)
  2. Sitemap de productos + datos JSON-LD (schema.org/Product)
  3. La URL dada, leyendo JSON-LD si lo tiene
Respeta robots.txt y espera entre pedidos.
"""
import argparse, csv, json, os, re, shutil, sys, time, unicodedata
from urllib.parse import urljoin, urlparse, parse_qs, urlencode
from urllib import robotparser

import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (compatible; CatalogoBot/1.0)"
DELAY = 1.0
MAX_PRODUCTOS_SITEMAP = 300
SOLO_MUJER = False
MAX_REQ = 250      # pedidos máximos por tienda en el modo HTML
MAX_CAT = 40       # categorías máximas por tienda
MAX_PAG = 12       # páginas máximas por categoría

# ---------------------------------------------------------------- clasificador
def norm(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")

# El orden importa: lo primero que coincida gana.
REGLAS = [
    ("CALZADO", "Botas y botinetas", r"\bbotas?\b|botin|bototo|\bboots?\b|borcego|texana|botineta|belugo"),
    ("CALZADO", "Sandalias y ojotas", r"sandalia|ojota|chancleta|sandal\b|\bslides?\b|havaiana|chinela"),
    ("CALZADO", "Pantuflas y zuecos", r"pantufla|zueco|clog\b"),
    ("CALZADO", "Zapatillas y championes", r"champion|zapatilla|zapas\b|sneaker|trainer|air max|air force|stan smith|superstar|samba|gazelle|old skool|chuck taylor|dunk low"),
    ("CALZADO", "Zapatos y mocasines", r"zapato|mocasin|stiletto|ballerina|balerina|loafer|\bderby\b|\bchatas?\b|chatita|alpargata"),
    ("CALZADO", "Otro calzado", r"zapat|zapas|zapatilla|sandalia|bota|botin|bototo|alpargata|ojota|chancleta|mocasin|stiletto|plataforma|sneaker|shoe|\bboots?\b|sandal|loafer|ballerina|chinela|pantufla|calzado"),
    ("CALZADO", "Otro calzado", r"champion|zueco|clog\b|\bmules?\b|pantufla|havaiana"),
    ("ACCESORIOS", "Accesorios", r"cartera|bolso|mochila|riñonera|rinonera|billetera|monedero|cinturon|correa|bufanda|pañuelo|panuelo|gorro|gorra|sombrero|lente|anteojo|gafa|arete|aro\b|aros\b|collar|pulsera|anillo|reloj|diadema|vincha|scrunchie|media|guante|paraguas|bijou|joya|bag\b|belt|scarf|hat\b|cap\b|sunglass|earring|necklace|bracelet|wallet|backpack|tote|clutch"),
    ("ACCESORIOS", "Accesorios", r"cinto|broche|pinza|bisuter|paragua|antifaz|colero|hebilla|mascara de dormir|almohada de viaje|neceser|estuche|llavero|charm\b|jibbitz|plantilla|cordones|calcetin|calceta|soquete|bandolera|cangrejera|pendiente|\bbolsa\b|necess?aire|porta ?documento|boina|panama|\bchal\b|calentador|^otros\b|vanity|\bpins?\b|caravana|argola|argolla|colgante(?! esferas)|funda(?! de (almohad|acolchado|edredon|duvet))|gomita|peine|matera|tapaboca|barbijo|mascarilla"),
    ("ROPA", "Jeans", r"jean|denim|vaquero|mom fit|baggy|palazzo jean"),
    ("ROPA", "Vestidos", r"vestido|dress|enterito|mono\b|monito|monoprenda|jumpsuit|solera|pollera|falda|skirt|maxi\b|midi\b"),
    ("ROPA", "Chaquetas", r"chaqueta|campera|abrigo|saco\b|blazer|tapado|parka|jacket|coat|chaleco|cardigan|sweater|sweatshirt|sudadera|buzo|canguro|hoodie|poncho|piloto|rompevientos|trench"),
    ("ROPA", "Chaquetas", r"anorak|gabardina|sueter|pullover|\bpolar\b|\bcapa\b|tricot|ruana|cazadora|trucker"),
    ("ROPA", "Trajes de baño", r"traje de bano|bikini|\bmalla\b|vedetina|triangulo|\bbottoms?\b|trikini|banador|pareo|salida de playa|enteriz|^tiras\b|^armado\b"),
    ("ROPA", "Deportivos", r"deportiv|legging|calza\b|calzas\b|top deportivo|short deportivo|jogger|jogging|training|sport|running|yoga|gym|fitness|active|malla|bikini|pantalon deportivo|conjunto deportivo|biker"),
    ("ROPA", "Remeras y tops", r"remera|camiseta|t-shirt|tshirt|tee\b|musculosa|top\b|tops\b|polera|tank|body\b|bodysuit|crop|chomba|polo\b"),
    ("ROPA", "Blusas", r"blusa|blouse|tunica|kimono"),
    ("ROPA", "Camisas", r"camisa|shirt|camisola"),
    ("ROPA", "Pantalones", r"bombacha.*campo|campo.*bombacha"),
    ("ROPA", "Remeras y tops", r"corset|corse\b|bustier"),
    ("ROPA", "Shorts y bermudas", r"\bshorts?\b|bermuda"),
    ("ROPA", "Pantalones", r"pantalon|pantalones|trouser|pants\b|palazzo|babucha|sarouel|saruel|barrel|culotte|\bcargo\b|chino\b"),
    ("ROPA", "Ropa interior y pijamas", r"bombacha|panty|pantie|panties|undies|babydoll|brazilian|soutien|sosten|corpino|bralette|tanga|cola ?less|colaless|cubre pezon|boxer|slip\b|calzon|lenceria|ropa interior|faja\b|camison|pijama|bata\b|salida de bano|\brobe\b|sleep"),
    ("ROPA", "Otra ropa", r"pantalon|short|bermuda|pijama|ropa interior|corpiño|corpino|bombacha|lenceria|sosten|pantalón|trouser|pants|sleep|conjunto|set\b"),
    ("ROPA", "Otra ropa", r"babucha|palazzo|culotte|tanga|cola less|cubre pezon|boxer|calzon|faja\b|camison|bata\b|salida de bano|robe\b"),
    ("NO ES MODA", "Hogar y otros", r"\bplatos?\b|\bcopas?\b|bowl|\btazas?\b|\bvasos?\b|botella|candelabro|servilleter|bandeja|utensill|manguera|luces|\bled\b|arbol|\bvelas?\b|almohada|gift card|e-gift|tarjeta de regalo|mantel|jarron|florero|difusor|sahumerio|canasto|cesto|\bmesa\b|cortina|alfombra|cuadro|espejo|termo\b|picada|\btabla\b|\bjarra\b|cubiertos|\bollas?\b|sarten|decoracion|navidad|pinatas?|pelota|balon|raqueta|canillera|inflador|bidon|paleta|pesas|colchoneta|bicicleta|\bcasco\b|betun|limpiador|impermeabilizante|cepillo|desodorante|vibrador|silla|sillon|\bmantas?\b|plaid|frazada|sabana|toallon|cobertor|servillet|libro|juego|juguete|babero|actividade?s?|puzzle|rompecabeza|peluche|lapiz|lapicera|boligrafo|cuaderno|libreta|sticker|acolchado|edredon|duvet|fuente|almohad|brocha|maquillaje|\bmate\b|esferas"),
]

TIENDAS_CALZADO = ("birkenstock", "annechaussure", "crocs", "freewayshoes", "hushpuppies", "pasqualini",
                   "victorcalzados", "marcelcalzados", "macri", "triny", "toto.com", "bernachin",
                   "fan.uy", "pricebox", "stadium", "merrell", "rkflife")

DEFECTO_TIENDA = {"rotundastore": ("ROPA", "Trajes de baño"), "maria-cher": ("ROPA", "Jeans"), "forusuy": ("ACCESORIOS", "Accesorios")}

def por_defecto(cat, sub, dominio):
    if cat == "SIN CLASIFICAR":
        d = (dominio or "").lower()
        for k, v in DEFECTO_TIENDA.items():
            if k in d:
                return v
        if any(k in d for k in TIENDAS_CALZADO):
            return "CALZADO", "Otro calzado"
    return cat, sub

def titulo_basura(t):
    return bool(re.search(r"ListadoProductos|marcador de posici|placeholder", t or "", re.I))

def clasificar(titulo, tipo="", tags=""):
    """Devuelve (categoria, subcategoria). Prioriza el título; usa tipo/tags de apoyo."""
    for fuente in (norm(titulo), norm(f"{tipo} {tags}")):
        if not fuente:
            continue
        for cat, sub, rx in REGLAS:
            if re.search(rx, fuente):
                return cat, sub
    return "SIN CLASIFICAR", ""

RX_NO_MUJER = r"hombre|masculin|varon|\bmen\b|\bmens\b|caballero|\bnino|\bninos|kids|infantil|bebe|\bboys?\b|\bnina|\bninas|junior|\bjr\b|escolar|\bmale\b"
RX_MUJER = r"mujer|femenin|dama|women|\bgirls?\b"

def es_de_mujer(texto):
    t = norm(texto)
    return not (re.search(RX_NO_MUJER, t) and not re.search(RX_MUJER, t))

def limpiar_titulo(t):
    t = re.sub(r"\s*image number\s+\w+\s*$", "", " ".join((t or "").split()), flags=re.I)
    return t.strip(' "')

# ---------------------------------------------------------------- red
sesion = requests.Session()
sesion.headers["User-Agent"] = UA

def get(url, **kw):
    time.sleep(DELAY)
    return sesion.get(url, timeout=20, **kw)

def permitido(base, url, cache={}):
    if base not in cache:
        # Se lee robots.txt con nuestra propia identificación (el lector estándar de Python usa otra
        # y algunos sitios responden 403, lo que hacía creer que todo estaba prohibido).
        rp = robotparser.RobotFileParser()
        try:
            r = sesion.get(urljoin(base, "/robots.txt"), timeout=15)
            if r.status_code == 200 and "<html" not in r.text[:300].lower():
                rp.parse(r.text.splitlines())
            else:
                rp = None   # sin robots.txt utilizable: no hay restricciones declaradas
        except Exception:
            rp = None
        cache[base] = rp
    rp = cache[base]
    return True if rp is None else rp.can_fetch(UA, url)

# ---------------------------------------------------------------- extractores
def url_img(x):
    """Acepta str, lista o dict (JSON-LD) y devuelve una URL https o ''."""
    if isinstance(x, list):
        x = x[0] if x else ""
    if isinstance(x, dict):
        x = x.get("url") or x.get("contentUrl") or ""
    x = str(x or "").strip()
    if x.startswith("//"):
        x = "https:" + x
    return x if x.startswith("http") else ""
def shopify(base):
    out, pagina = [], 1
    while pagina <= 40:
        url = f"{base}/products.json?limit=250&page={pagina}"
        if not permitido(base, url):
            break
        try:
            r = get(url)
            prods = r.json().get("products", []) if r.ok else []
        except Exception:
            break
        if not prods:
            break
        for p in prods:
            v = (p.get("variants") or [{}])[0]
            tags = p.get("tags", "")
            tags = ", ".join(tags) if isinstance(tags, list) else tags
            imgs = p.get("images") or []
            out.append(dict(titulo=p.get("title", ""), tipo=p.get("product_type", ""),
                            tags=tags, precio=v.get("price", ""),
                            imagen=url_img(imgs[0].get("src") if imgs else ""),
                            url=f"{base}/products/{p.get('handle','')}"))
        pagina += 1
    return out

def vtex_parse(lista, base):
    out = []
    for p in lista:
        if not isinstance(p, dict):
            continue
        cats = " ".join(p.get("categories") or [])
        try:
            precio = p["items"][0]["sellers"][0]["commertialOffer"]["Price"]
        except Exception:
            precio = ""
        try:
            imagen = url_img(p["items"][0]["images"][0]["imageUrl"])
        except Exception:
            imagen = ""
        out.append(dict(titulo=p.get("productName", ""), tipo=cats,
                        tags=p.get("brand", ""), precio=precio, imagen=imagen,
                        url=p.get("link") or urljoin(base, p.get("linkText", "") + "/p")))
    return out

def vtex(base, url_original):
    """API pública de catálogo de VTEX. Prueba la raíz y el primer segmento del path (ej. /uy)."""
    candidatos = [base]
    seg = urlparse(url_original).path.strip("/").split("/")[0]
    if seg:
        candidatos.append(f"{base}/{seg}")
    for b in candidatos:
        out, desde = [], 0
        while desde < 2500:
            url = f"{b}/api/catalog_system/pub/products/search?_from={desde}&_to={desde+49}"
            if not permitido(base, url):
                break
            try:
                r = get(url)
                lista = r.json() if r.ok else []
            except Exception:
                break
            if not isinstance(lista, list) or not lista:
                break
            out += vtex_parse(lista, base)
            desde += 50
        if out:
            return out
    return []

def jsonld_productos(html, url):
    out = []
    soup = BeautifulSoup(html, "html.parser")
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except Exception:
            continue
        pila = data if isinstance(data, list) else [data]
        while pila:
            d = pila.pop()
            if isinstance(d, dict):
                if "@graph" in d:
                    pila.extend(d["@graph"])
                t = d.get("@type")
                if t == "Product" or (isinstance(t, list) and "Product" in t):
                    o = d.get("offers") or {}
                    o = o[0] if isinstance(o, list) and o else o
                    out.append(dict(titulo=d.get("name", ""), tipo=str(d.get("category", "")),
                                    tags="", precio=(o or {}).get("price", ""),
                                    imagen=url_img(d.get("image")),
                                    url=d.get("url") or url))
            elif isinstance(d, list):
                pila.extend(d)
    return out

# ---------------------------------------------------------------- modo HTML (Fenicio, Salesforce, etc.)
def _h(x):
    return re.sub(r"^www\.", "", (x or "").lower())

RX_PRODUCTO = re.compile(r"(_[A-Za-z0-9]+_\d+/?$)|(_[A-Za-z0-9]*\d[A-Za-z0-9]*_[A-Za-z0-9]{1,20}/?$)|(/\d{6,}[^/]*\.html$)|(/(product|producto|productos|item|articulo)/[^/?#]+)|(/p/[^/?#]+)|(/[^/?#]+/p/?$)", re.I)
RX_BASURA = re.compile(r"mi-cuenta|login|logout|salir|carrito|\bcart\b|checkout|contacto|contact|tiendas|sucursal|terminos|condiciones|politica|privacidad|envios|cambios|devoluciones|como-comprar|preguntas|faq|blog|newsletter|wish|favorit|empresa|nosotros|franquicia|trabaja|gift|guia|ayuda|rastre|mayor|bases", re.I)
RX_FUERA = re.compile(r"hombre|\bman\b|\bmen\b|kids|nino|niño|infantil|bebe|\bhome\b|hogar|decoraci|mascota|sextoy|perfum|beauty|cocina|living|dormitorio|vajilla|jardin|lookbook|editorial|campana|caballero|varon|\bnina|niña|junior|escolar|boys|uniforme|/sale\b|/outlet\b", re.I)

def _precio(txt):
    m = re.search(r"(?:\$U?|UYU)\s*(\d[\d.,]*)", txt)
    if not m:
        return ""
    v = m.group(1).rstrip(".,")
    if "," in v:
        v = v.replace(".", "").replace(",", ".")
    elif re.search(r"\.\d{3}($|\.)", v):
        v = v.replace(".", "")
    return v

def _img_de(img, pagina_url):
    for k in ("data-src", "data-original", "data-lazy-src", "data-lazy", "src"):
        v = img.get(k)
        if v and not v.startswith("data:"):
            return url_img(urljoin(pagina_url, v))
    ss = img.get("srcset") or img.get("data-srcset") or ""
    if ss:
        return url_img(urljoin(pagina_url, ss.split(",")[0].strip().split(" ")[0]))
    return ""

def parse_listado(html, pagina_url, base, laxo=False):
    """Extrae productos de una página de listado. laxo=True acepta cualquier enlace con foto y precio."""
    host = urlparse(base).netloc
    soup = BeautifulSoup(html, "html.parser")
    prods = {}

    def absurl(a):
        return urljoin(pagina_url, a["href"].split("#")[0])

    def es_tile(a):
        pu = urlparse(absurl(a))
        if _h(pu.netloc) != _h(host):
            return False
        if laxo:
            return a.find("img") is not None and pu.path not in ("", "/") and not RX_BASURA.search(pu.path)
        return bool(RX_PRODUCTO.search(pu.path))

    for a in soup.find_all("a", href=True):
        if not es_tile(a):
            continue
        key = absurl(a).split("?")[0]
        d = prods.setdefault(key, dict(titulo="", rango=0, imagen="", precio="", url=key))
        img = a.find("img")
        t, r = (a.get("title") or "").strip(), 3
        if not t and img:
            t, r = (img.get("alt") or img.get("title") or "").strip(), 2
            if titulo_basura(t):
                t = ""
        if not t:
            t, r = a.get_text(" ", strip=True), 1
        if t and r > d["rango"]:
            d["titulo"], d["rango"] = t, r
        if img and not d["imagen"]:
            d["imagen"] = _img_de(img, pagina_url)
        if not d["precio"]:
            nodo = a
            for _ in range(5):
                nodo = nodo.parent
                if nodo is None:
                    break
                if len({absurl(x).split("?")[0] for x in nodo.find_all("a", href=True) if es_tile(x)}) > 1:
                    break
                p = _precio(nodo.get_text(" ", strip=True))
                if p:
                    d["precio"] = p
                    break
    out = []
    for d in prods.values():
        d["titulo"] = limpiar_titulo(d["titulo"])
        if d["titulo"] and not titulo_basura(d["titulo"]) and (not laxo or d["precio"]):
            d.pop("rango")
            out.append(d)
    return out, soup

def links_listado(soup, pagina_url, host):
    cats, pags = [], []
    for a in soup.find_all("a", href=True):
        h = urljoin(pagina_url, a["href"].split("#")[0])
        pu = urlparse(h)
        if pu.scheme not in ("http", "https") or _h(pu.netloc) != _h(host):
            continue
        if RX_PRODUCTO.search(pu.path) or re.search(r"\.(jpe?g|png|gif|svg|webp|pdf|css|js)$", pu.path, re.I):
            continue
        q = parse_qs(pu.query)
        if any(k in q for k in ("pag", "page", "pagina", "p", "start")):
            pags.append(h)
        elif not pu.query and pu.path.strip("/") and not RX_BASURA.search(pu.path) and not RX_FUERA.search(pu.path):
            cats.append(h)
    return list(dict.fromkeys(cats)), list(dict.fromkeys(pags))

def _con_param(url, k, n):
    pu = urlparse(url)
    q = parse_qs(pu.query)
    q[k] = [str(n)]
    return pu._replace(query=urlencode(q, doseq=True)).geturl()

def html_catalogo(base, url_inicio):
    host = urlparse(base).netloc
    cache, hallados = {}, {}
    estado = dict(reqs=0, laxo=False)

    def traer(u):
        if u in cache:
            return cache[u]
        if estado["reqs"] >= MAX_REQ or not permitido(base, u):
            return None
        estado["reqs"] += 1
        try:
            r = get(u)
            cache[u] = r.text if r.ok else None
        except Exception:
            cache[u] = None
        return cache[u]

    def agregar(prods, cat):
        nuevos = 0
        for d in prods:
            if d["url"] not in hallados:
                d["tipo"], d["tags"] = urlparse(cat).path, ""
                hallados[d["url"]] = d
                nuevos += 1
        return nuevos

    html = traer(url_inicio)
    if not html:
        return []
    sfcc = "demandware" in html
    prods, soup = parse_listado(html, url_inicio, base)
    if len(prods) < 5:
        p2, s2 = parse_listado(html, url_inicio, base, laxo=True)
        if len(p2) > len(prods):
            prods, soup, estado["laxo"] = p2, s2, True
    agregar(prods, url_inicio)
    cats, _ = links_listado(soup, url_inicio, host)
    ini = url_inicio.rstrip("/")
    cats = [c for c in cats if c.rstrip("/") != ini][:MAX_CAT]
    if urlparse(url_inicio).path.strip("/"):
        cats = [url_inicio] + cats

    for cat in cats:
        param = None
        for n in range(1, MAX_PAG + 1):
            if sfcc:
                u = f"{cat}{'&' if '?' in cat else '?'}start={(n-1)*48}&sz=48"
            elif n == 1:
                u = cat
            else:
                u = None
            if u is None:  # paginación genérica
                intentos = [param] if param else ["pag", "page"]
                ps, nuevos = [], 0
                for k in intentos:
                    h = traer(_con_param(cat, k, n))
                    if not h:
                        continue
                    ps, _s = parse_listado(h, _con_param(cat, k, n), base, estado["laxo"])
                    nuevos = agregar(ps, cat)
                    if nuevos:
                        param = k
                        break
                if not nuevos:
                    break
                continue
            h = traer(u)
            if not h:
                break
            ps, sp = parse_listado(h, u, base, estado["laxo"])
            if n == 1 and not sfcc:
                _c, pags = links_listado(sp, u, host)
                for pg in pags:
                    q = parse_qs(urlparse(pg).query)
                    for k in ("pag", "pagina", "page", "p"):
                        if k in q:
                            param = param or k
            if agregar(ps, cat) == 0:
                break
    return list(hallados.values())

def por_sitemap(base):
    urls_prod, otros, cola = [], [], [urljoin(base, "/sitemap.xml")]
    vistos = set()
    while cola and len(urls_prod) < MAX_PRODUCTOS_SITEMAP:
        sm = cola.pop(0)
        if sm in vistos:
            continue
        vistos.add(sm)
        try:
            r = get(sm)
        except Exception:
            continue
        if not r.ok:
            continue
        locs = re.findall(r"<loc>\s*(.*?)\s*</loc>", r.text)
        for loc in locs:
            if loc.endswith(".xml") or ".xml?" in loc:
                if "product" in loc.lower() or "producto" in loc.lower() or not urls_prod:
                    cola.append(loc)
            elif re.search(r"/(product|producto|p|item)s?/", loc):
                urls_prod.append(loc)
            else:
                otros.append(loc)
    if not urls_prod:  # tiendas con productos en la raíz (ej. Jumpseller): probar páginas de 1-2 niveles
        urls_prod = [u for u in otros if urlparse(u).path.strip("/").count("/") <= 1
                     and urlparse(u).path.strip("/") and not RX_BASURA.search(u) and not RX_FUERA.search(u)]
    out = []
    for u in urls_prod[:MAX_PRODUCTOS_SITEMAP]:
        if not permitido(base, u):
            continue
        try:
            r = get(u)
            if r.ok:
                out.extend(jsonld_productos(r.text, u))
        except Exception:
            pass
    return out

def procesar_tienda(url):
    url = url if url.startswith("http") else "https://" + url
    p = urlparse(url)
    try:  # seguir redirecciones (ej. sin www -> con www)
        r0 = get(url)
        if r0.url:
            url, p = r0.url, urlparse(r0.url)
    except Exception:
        pass
    base = f"{p.scheme}://{p.netloc}"
    print(f"→ {base}", file=sys.stderr)
    prods = shopify(base) or vtex(base, url) or html_catalogo(base, url) or por_sitemap(base)
    if not prods:
        try:
            r = get(url)
            prods = jsonld_productos(r.text, url) if r.ok else []
        except Exception:
            prods = []
    print(f"   {len(prods)} productos", file=sys.stderr)
    filas = []
    for pr in prods:
        if SOLO_MUJER and not es_de_mujer(f"{pr['titulo']} {pr['tipo']} {pr['tags']} {pr['url']}"):
            continue
        cat, sub = clasificar(pr["titulo"], pr["tipo"], pr["tags"])
        cat, sub = por_defecto(cat, sub, p.netloc)
        filas.append(dict(tienda=p.netloc, categoria=cat, subcategoria=sub,
                          titulo=pr["titulo"], precio=pr["precio"], url=pr["url"],
                          imagen=pr.get("imagen", "")))
    return filas

PLANTILLA_HTML = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Catálogo tiendas UY</title>
<link rel="manifest" href="manifest.webmanifest"><meta name="theme-color" content="#7c3aed">
<link rel="icon" href="icon-192.png"><link rel="apple-touch-icon" href="icon-192.png">
<style>
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--card:#f4f4f5;--acc:#7c3aed}
@media(prefers-color-scheme:dark){:root{--bg:#121212;--fg:#eee;--mut:#9a9a9a;--card:#1f1f22;--acc:#a78bfa}}
body{margin:0;font-family:system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;background:var(--bg);padding:10px;border-bottom:1px solid var(--card)}
input,select{width:100%;box-sizing:border-box;padding:10px;margin:3px 0;border-radius:8px;border:1px solid var(--mut);background:var(--card);color:var(--fg);font-size:16px}
.chips{display:flex;gap:6px;overflow-x:auto;padding:4px 0}
.chip{padding:6px 12px;border-radius:999px;background:var(--card);white-space:nowrap;cursor:pointer;font-size:14px}
.chip.on{background:var(--acc);color:#fff}
#lista{padding:10px;display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
@media(min-width:700px){#lista{grid-template-columns:repeat(4,1fr)}}
a.it{display:block;padding:6px;border-radius:10px;background:var(--card);color:inherit;text-decoration:none;font-size:14px;overflow:hidden}
a.it img{width:100%;aspect-ratio:3/4;object-fit:cover;border-radius:8px;background:#8884;display:block;margin-bottom:6px}
.t{line-height:1.25}
button{grid-column:1/-1}
.m{color:var(--mut);font-size:13px;margin-top:3px}
button{width:100%;padding:12px;border:0;border-radius:8px;background:var(--acc);color:#fff;font-size:16px}
</style></head><body>
<header><input id="q" type="search" placeholder="Buscar (ej. vestido negro)">
<div class="chips" id="chips"></div><select id="t"></select><select id="o"><option value="">Orden: variado</option><option value="a">Precio: menor a mayor</option><option value="d">Precio: mayor a menor</option></select><div class="m" id="n"></div></header>
<div id="lista"></div>
<script>
const D=__DATA__;const FECHA="__FECHA__";let cat="",lim=100;
const q=document.getElementById("q"),t=document.getElementById("t"),o=document.getElementById("o"),L=document.getElementById("lista"),C=document.getElementById("chips"),N=document.getElementById("n");
const cats=["",...new Set(D.map(x=>x.sub||x.cat))].sort();
const tiendas=["",...new Set(D.map(x=>x.tienda))].sort();
t.innerHTML=tiendas.map(x=>`<option value="${x}">${x||"Todas las tiendas"}</option>`).join("");
function chips(){C.innerHTML="";cats.forEach(c=>{const e=document.createElement("div");e.className="chip"+(c===cat?" on":"");e.textContent=c||"Todo";e.onclick=()=>{cat=c;lim=100;chips();draw()};C.appendChild(e)})}
function draw(){const w=q.value.toLowerCase().split(" ").filter(Boolean);
let r=D.filter(x=>(!cat||(x.sub||x.cat)===cat)&&(!t.value||x.tienda===t.value)&&w.every(k=>(x.titulo+" "+x.tienda).toLowerCase().includes(k)));
if(o.value){const f=x=>{const v=parseFloat(x.precio);return isNaN(v)?(o.value==="a"?1e12:-1):v};r=r.slice().sort((a,b)=>o.value==="a"?f(a)-f(b):f(b)-f(a))}N.textContent=r.length+" productos · actualizado el "+FECHA;L.innerHTML="";
r.slice(0,lim).forEach(x=>{const a=document.createElement("a");a.className="it";a.href=x.url;a.target="_blank";a.rel="noopener";
a.innerHTML="<img loading='lazy' referrerpolicy='no-referrer' alt=''><div class='t'></div><div class='m'></div>";if(x.img)a.children[0].src=x.img;else a.children[0].style.visibility="hidden";a.children[1].textContent=x.titulo;a.children[2].textContent=(x.sub||x.cat)+" · "+x.tienda+(x.precio?" · $"+x.precio:"");L.appendChild(a)});
if(r.length>lim){const b=document.createElement("button");b.textContent="Ver más";b.onclick=()=>{lim+=100;draw()};L.appendChild(b)}}
q.oninput=()=>{lim=100;draw()};t.onchange=()=>{lim=100;draw()};o.onchange=()=>{lim=100;draw()};chips();draw();
if("serviceWorker" in navigator)navigator.serviceWorker.register("sw.js").catch(()=>{});
</script></body></html>"""

SW_JS = """const C="catalogo-__V__";
self.addEventListener("install",e=>{e.waitUntil(caches.open(C).then(c=>Promise.all(["__HTML__","manifest.webmanifest","icon-192.png","icon-512.png"].map(u=>c.add(u).catch(()=>{})))).then(()=>self.skipWaiting()))});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==C).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
self.addEventListener("fetch",e=>{
  const r=e.request,u=new URL(r.url);
  if(r.method!=="GET"||u.origin!==location.origin)return;
  e.respondWith(fetch(r).then(x=>{if(x.ok){const cp=x.clone();caches.open(C).then(c=>c.put(r,cp))}return x}).catch(()=>caches.match(r,{ignoreSearch:true}).then(x=>x||caches.match("__HTML__"))));
});
"""

def escribir_app(ruta):
    """Archivos que permiten instalar la página como app: manifest + service worker (funciona sin el servidor)."""
    carpeta, nombre = os.path.dirname(os.path.abspath(ruta)), os.path.basename(ruta)
    manifest = dict(name="Catálogo tiendas UY", short_name="Catálogo", start_url="./", scope="./",
                    display="standalone", background_color="#7c3aed", theme_color="#7c3aed", lang="es",
                    icons=[dict(src="icon-192.png", sizes="192x192", type="image/png", purpose="any maskable"),
                           dict(src="icon-512.png", sizes="512x512", type="image/png", purpose="any maskable")])
    with open(os.path.join(carpeta, "manifest.webmanifest"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False)
    with open(os.path.join(carpeta, "sw.js"), "w", encoding="utf-8") as f:
        f.write(SW_JS.replace("__V__", str(int(time.time()))).replace("__HTML__", "./"))
    # index.html para abrir la carpeta directamente, y carpeta "publicar" lista para subir a un hosting
    if nombre != "index.html":
        shutil.copy(ruta, os.path.join(carpeta, "index.html"))
    pub = os.path.join(carpeta, "publicar")
    os.makedirs(pub, exist_ok=True)
    shutil.copy(ruta, os.path.join(pub, "index.html"))
    for n in ("sw.js", "manifest.webmanifest", "icon-192.png", "icon-512.png"):
        origen = os.path.join(carpeta, n)
        if os.path.exists(origen):
            shutil.copy(origen, os.path.join(pub, n))

def filas_previas(ruta_html):
    """Lee los productos del catálogo publicado anteriormente (están dentro de index.html)."""
    try:
        h = open(ruta_html, encoding="utf-8").read()
        i = h.index("const D=") + len("const D=")
        datos, _fin = json.JSONDecoder().raw_decode(h[i:])
    except Exception as e:
        print(f"No se pudo leer el catálogo anterior ({e})", file=sys.stderr)
        return []
    return [dict(tienda=d["tienda"], categoria=d["cat"], subcategoria=d["sub"], titulo=d["titulo"],
                 precio=d.get("precio", ""), url=d["url"], imagen=d.get("img", "")) for d in datos]

def conservar_anteriores(todas, ruta_html):
    """Si una tienda trae 0 productos o menos del 60 % de los que tenía, se conservan los anteriores."""
    from collections import Counter
    previas = filas_previas(ruta_html)
    viejos = Counter(r["tienda"] for r in previas)
    nuevos = Counter(r["tienda"] for r in todas)
    vistos = {r["url"] for r in todas}
    for tienda, n_viejo in viejos.items():
        n_nuevo = nuevos.get(tienda, 0)
        if n_viejo >= 30 and n_nuevo < 0.6 * n_viejo:
            extra = [r for r in previas if r["tienda"] == tienda and r["url"] not in vistos]
            todas.extend(extra)
            print(f"   {tienda}: {n_nuevo} nuevos de {n_viejo} anteriores; se conservan {len(extra)} anteriores", file=sys.stderr)
    return todas

def mezclar_tiendas(filas):
    """Reparte una de cada tienda por vez, para que la primera pantalla sea variada."""
    import random
    from itertools import zip_longest
    rnd = random.Random(7)
    por_tienda = {}
    for f in filas:
        por_tienda.setdefault(f["tienda"], []).append(f)
    listas = list(por_tienda.values())
    for l in listas:
        rnd.shuffle(l)
    rnd.shuffle(listas)
    return [f for grupo in zip_longest(*listas) for f in grupo if f]

def escribir_html(filas, ruta):
    filas = mezclar_tiendas([f for f in filas if f["categoria"] != "NO ES MODA"])
    datos = [dict(tienda=f["tienda"], cat=f["categoria"], sub=f["subcategoria"],
                  titulo=f["titulo"], precio=f["precio"], url=f["url"], img=f.get("imagen", "")) for f in filas]
    js = json.dumps(datos, ensure_ascii=False).replace("</", "<\\/")
    with open(ruta, "w", encoding="utf-8") as f:
        f.write(PLANTILLA_HTML.replace("__DATA__", js).replace("__FECHA__", time.strftime("%d/%m/%Y")))
    escribir_app(ruta)

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tiendas", nargs="*", help="URLs de las tiendas")
    ap.add_argument("-f", "--archivo", help="archivo con una URL por línea")
    ap.add_argument("-o", "--salida", default="catalogo.csv")
    ap.add_argument("--solo-mujer", action="store_true", help="descarta productos de hombre/niños (útil en Zara, H&M, Levi's, Birkenstock)")
    ap.add_argument("--conservar", help="index.html anterior: conserva los productos de tiendas que ahora traen 0 o muy pocos")
    ap.add_argument("--desde-csv", nargs="+", help="reclasifica y regenera el HTML a partir de un CSV ya generado, sin volver a rastrear")
    a = ap.parse_args()
    global SOLO_MUJER
    SOLO_MUJER = a.solo_mujer
    urls = list(a.tiendas)
    if a.archivo:
        urls += [l.strip() for l in open(a.archivo, encoding="utf-8") if l.strip() and not l.startswith("#")]
    if not urls and not a.desde_csv:
        ap.error("indicá al menos una tienda")

    todas = []
    if a.desde_csv:
        vistos = set()
        for ruta in a.desde_csv:
            with open(ruta, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    if r.get("url") in vistos:
                        continue
                    vistos.add(r.get("url"))
                    r["titulo"] = limpiar_titulo(r["titulo"])
                    if titulo_basura(r["titulo"]):
                        continue
                    if r.get("categoria") in ("", None, "SIN CLASIFICAR", "NO ES MODA") or r.get("subcategoria") in ("Camisas, blusas y remeras", "Otra ropa", "Calzado", "Deportivos"):
                        nc, ns = clasificar(r["titulo"])
                        nc, ns = por_defecto(nc, ns, r.get("tienda") or "")
                        if nc != "SIN CLASIFICAR" or not r.get("categoria"):
                            r["categoria"], r["subcategoria"] = nc, ns
                    if r.get("subcategoria") == "Calzado":
                        r["subcategoria"] = "Otro calzado"
                    r.setdefault("imagen", "")
                    todas.append(r)
        if a.conservar:
            todas = conservar_anteriores(todas, a.conservar)
    else:
        for u in urls:
            todas += procesar_tienda(u)

    with open(a.salida, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["tienda", "categoria", "subcategoria", "titulo", "precio", "url", "imagen"])
        w.writeheader(); w.writerows(todas)

    ruta_html = re.sub(r"\.csv$", "", a.salida) + ".html"
    escribir_html(todas, ruta_html)
    resumen = {}
    for r in todas:
        k = (r["categoria"], r["subcategoria"])
        resumen[k] = resumen.get(k, 0) + 1
    print(f"\nGuardado en {a.salida} y {ruta_html} ({len(todas)} productos)")
    for (c, s), n in sorted(resumen.items()):
        print(f"  {c:15} {s:28} {n}")

if __name__ == "__main__":
    main()
