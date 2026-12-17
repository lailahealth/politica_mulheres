#!/usr/bin/env python3 -I
"""Extrai links de comprovação (OPM, fundo, conselho, procuradoria) dos PDFs
de análise e grava em municipios_mg.json no campo `fontes`.
Uso: python3 -I scripts/extrair_fontes.py [--write]
"""
import json, re, subprocess, sys, unicodedata, glob, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JSON = os.path.join(ROOT, 'municipios_mg.json')
ARQ = os.path.join(ROOT, 'arquivos')
TIPOS = ['opm', 'fundo', 'conselho', 'procuradoria']
LABEL = {'opm': 'OPM', 'fundo': 'Fundo / Recurso', 'conselho': 'Conselho Municipal', 'procuradoria': 'Procuradoria da Mulher'}

def norm(s):
    return unicodedata.normalize('NFD', s).encode('ascii', 'ignore').decode().lower().strip()

def pdf_text(path):
    """Texto do PDF linha a linha; hiperlinks (anotações) viram marcadores ⟦url|texto⟧
    no lugar do texto âncora, pois o texto impresso quebra/trunca as URLs."""
    import html, pypdf
    xml = subprocess.run(['pdftotext', '-bbox-layout', path, '-'], capture_output=True, text=True, check=True).stdout
    reader = pypdf.PdfReader(path)
    pages = re.split(r'(?=<page )', xml)[1:]
    out = []
    for pg, page in zip(pages, reader.pages):
        H = float(re.search(r'height="([\d.]+)"', pg).group(1))
        rects = []
        for a in page.get('/Annots') or []:
            o = a.get_object(); act = o.get('/A')
            if act and '/URI' in act.get_object():
                x0, y0, x1, y1 = [float(v) for v in o['/Rect']]
                rects.append((min(x0, x1), H - max(y0, y1), max(x0, x1), H - min(y0, y1), str(act.get_object()['/URI'])))
        used = {}
        for ln in re.findall(r'<line .*?</line>', pg, re.S):
            parts = []
            for m in re.finditer(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>', ln):
                x0, y0, x1, y1 = [float(v) for v in m.groups()[:4]]
                w = html.unescape(m.group(5))
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                hit = next((i for i, r in enumerate(rects) if r[0] - 1 <= cx <= r[2] + 1 and r[1] - 1 <= cy <= r[3] + 1), None)
                parts.append((hit, w))
            line, last = [], 'x'
            for hit, w in parts:
                if hit is None:
                    line.append(w); last = None
                else:
                    used.setdefault(hit, []).append(w)
                    if last != hit:
                        line.append('\x00%d\x01' % hit)
                    last = hit
            out.append(' '.join(line))
        # troca placeholders pelo marcador completo (âncora acumulada)
        for k in range(len(out) - len(re.findall(r'<line ', pg)), len(out)):
            out[k] = re.sub('\x00(\\d+)\x01', lambda m: '\u27e6%s|%s\u27e7' % (rects[int(m.group(1))][4], ' '.join(used[int(m.group(1))])[:100].replace('|', '/')), out[k]).strip()
    return '\n'.join(out)

URL_RE = re.compile(r'\u27e6[^\u27e7]+\u27e7|https?://\S+')

def nxt_stop(url):
    return bool(re.search(r'\.(pdf|html?|php|aspx?)$', url, re.I))

def urls_in(lines):
    """Retorna [(titulo, url)] juntando URLs quebradas em várias linhas."""
    out = []
    clean = [re.sub(r'[\u200b●○•🔑■]', '', l).rstrip() for l in lines]
    i = 0
    while i < len(clean):
        ms = list(URL_RE.finditer(clean[i]))
        if not ms:
            i += 1; continue
        j = i + 1
        for mi, m in enumerate(ms):
            url = m.group(0)
            anchor = ''
            if url.startswith('\u27e6'):
                url, _, anchor = url[1:-1].partition('|')
            rest = clean[i][m.end():]
            if mi == len(ms) - 1:
                while j < len(clean) and not m.group(0).startswith('\u27e6') and not rest.strip() and not nxt_stop(url):
                    nxt = clean[j].strip()
                    tok = nxt.split(' ')[0] if nxt else ''
                    wrapped = tok and not tok.startswith('http') and '\u27e6' not in nxt and not tok.endswith(':') and not re.match(r'^\d+\.', tok)
                    if wrapped and (' ' not in nxt or re.search(r'[%/_=.\-\d]', tok)) and not (' ' in nxt and re.match(r'^[A-ZÀ-Ú][a-zà-ú]+$', tok)):
                        url += tok; j += 1
                        if ' ' in nxt: break  # restante da linha é outro texto
                    else:
                        break
                # parêntese na linha seguinte (ex.: "(Citada como ...)")
                if not rest.strip() and j < len(clean) and clean[j].strip().startswith('('):
                    rest = clean[j]
            tit = ''
            pm = re.search(r'\(([^)]{3,120})\)?', rest)
            if pm and not pm.group(1).startswith('http'): tit = pm.group(1).strip()
            if not tit:
                for k in range(i, min(i + 6, len(clean))):
                    km = re.search(r'Palavra[s]?-chave:?\s*(.+)', clean[k])
                    if km: tit = km.group(1).strip(' ".'); break
                    if k > i and URL_RE.search(clean[k]): break
            if not tit and anchor and not anchor.lower().startswith(('http', 'url', 'www')): tit = anchor
            out.append((tit, re.sub(r'[?&]utm_[^&\s]*', '', re.sub(r'[.,;)\]]+$', '', url))))
        i = j
    return out

SEC_KEYS = [('opm', ('opm', 'organismo')), ('fundo', ('fundo', 'recurso')), ('conselho', ('conselho',)),
            ('procuradoria', ('procuradoria',)),
            ('outro', ('plano', 'cream', 'cram', 'casa', 'delegacia', 'deam', 'conferencia', 'evento', 'programa', 'campanha', 'centro'))]

def section_of(line):
    """Detecta início de seção: título curto ('3. Conselho', 'Fundo ou recurso', '2- Conselho ...')
    ou item com dois-pontos ('● Conselho: Encontrado. ...')."""
    if URL_RE.search(line): return None
    raw = re.sub(r'[\u200b\ufe0f\u20e3]', '', line).strip()
    bullet = raw[:1] in '●○•■'
    raw = raw.lstrip('●○•■ ')
    body = re.sub(r'^[\W_]*(\d+[\W_]*)?', '', raw)
    numbered = bool(re.match(r'^\W*\d+\s*[.\-)–]\s*[^\W\d]', raw))
    t = norm(body)
    if t.startswith(('palavra', 'url', 'valor', 'status', 'link', 'fonte')): return None
    colon = ':' in body[:45]
    # título solto (sem marcador): curto, sem pontuação final e poucas palavras
    plain = (not line.startswith('        ') and len(body.split()) <= 10 and not body.rstrip().endswith(('.', ',', ';')))
    if not (numbered or ((bullet or colon) and body) or plain): return None
    for key, kws in SEC_KEYS:
        if any(t.startswith(k) for k in kws): return key
    return 'outro' if numbered else None

INDIRETO = re.compile(r'instagram|facebook|youtube|tiktok|g1\.globo|globo\.com|jornal|folha|estadao|uol\.com|noticias?\.|guia|radio|tv\.', re.I)

def classificar(links):
    """direto = link em site oficial (prefeitura, câmara, legislação); indireto = rede social/imprensa."""
    if not links: return 'sem_url'
    for l in links:
        host = re.sub(r'^https?://', '', l['url']).split('/')[0].lower()
        if not INDIRETO.search(host) and re.search(r'\.gov\.br|\.leg\.br|leis\.org|leismunicipais|legislacaodigital|camara|cm[a-z]+\.mg|\.mg\.|\.org\.br|\.com\.br|\.net', host):
            return 'direto'
    return 'indireto'

def nota_de(blk):
    """Texto descritivo da seção (antes de 'Palavra-chave'/'URL'/'Fonte'), sem cortar frases."""
    out = []
    for k, l in enumerate(blk):
        t = re.sub(r'[\u200b\ufe0f\u20e3●○•■✅❌🔑]', '', l).strip()
        if '\u27e6' in t or re.match(r'^(http|palavra|url|link|fonte|equipamento\s*\()', t, re.I):
            break
        if not t: continue
        if k == 0:
            m = re.match(r'^[^:]{0,90}:\s*(.*)$', t)
            t = m.group(1).strip() if m else ''
            if not t: continue
        t = re.sub(r'^(Status|Situação)\s*:\s*', '', t)
        t = re.sub(r'^(ENCONTRAD[OA]S?|EXISTE|SIM|Localizado|Presente|Detalhes)\b\W*', '', t).strip()
        t = re.sub(r'^Encontrad[oa]s?\.\s*', '', t).strip()
        if not t or (len(t) <= 12 and t.isupper()): continue
        # corta marcadores de fonte no meio da linha ("... Fonte:")
        t = re.split(r'\s+(?:Fontes?|Palavras?-chave)\b.*$', t)[0].strip()
        out.append(t)
        if re.search(r'\b(Fontes?|Palavras?-chave)\s*:?\s*$', l.strip()): break
        if len(out) >= 14: break
    txt = re.sub(r'\s+', ' ', ' '.join(out)).strip()
    txt = re.sub(r'\s*(Fontes?|Palavras?-chave)\s*:?$', '', txt).strip()
    txt = re.sub(r'\s*[—-]\s*ENCONTRAD[OA]S?\b', '', txt)
    txt = re.sub(r'^(Encontrad[oa]s?\b[.:—\s-]*)?(Equipamento\s*:\s*)?', '', txt, flags=re.I).strip()
    txt = re.sub(r'[\s→➜➔►▶>]+$', '', txt)
    if txt: txt = txt[0].upper() + txt[1:]
    if len(txt) > 520:  # corta só em fim de frase
        cut = max((m.end() for m in re.finditer(r'[.;!?](?=\s)', txt[:520])), default=0)
        if cut < 120:
            m = re.search(r'[.;!?](?=\s|$)', txt[520:900])
            cut = 520 + m.end() if m else len(txt)
        txt = txt[:cut].strip()
    return txt

def gerar_dados_js(data):
    """dados.js: mesmos dados do JSON como script (funciona abrindo o HTML direto, sem fetch)."""
    slim = {'municipios': [{'nome': m['nome'], 'servicos': m['servicos'], 'fontes': m.get('fontes', {})} for m in data['municipios']]}
    # cache-bust: o navegador/GitHub Pages guardam dados.js por ~10 min
    import time
    eq = os.path.join(ROOT, 'equipamento.html')
    html = open(eq, encoding='utf-8').read()
    open(eq, 'w', encoding='utf-8').write(re.sub(r'dados\.js\?v=\d+', 'dados.js?v=%d' % time.time(), html))
    with open(os.path.join(ROOT, 'dados.js'), 'w', encoding='utf-8') as fh:
        fh.write('// Gerado por scripts/extrair_fontes.py a partir de municipios_mg.json — não editar à mão.\nwindow.DADOS = ' + json.dumps(slim, ensure_ascii=False) + ';\n')

def main():
    data = json.load(open(JSON, encoding='utf-8'))
    muns = data['municipios']
    names = {norm(m['nome']): m['nome'] for m in muns}
    ordered = sorted(names, key=len, reverse=True)
    lines = []
    for f in sorted(os.path.join(ARQ, x) for x in os.listdir(ARQ) if norm(x).startswith('analise')):
        lines += pdf_text(f).split('\n')
    head_re = {n: re.compile(r'^' + re.escape(n) + r'(\s*[-–—/,(]?\s*(mg|minas gerais|politicas|levantamento).*|\s*\(\s*mg\s*\))?[\s.,]*$') for n in ordered}
    segs = {}; cur = None
    for l in lines:
        s = norm(l)
        if s and len(s) < 80 and not s[0].isdigit():
            for n in ordered:
                if s.startswith(n) and head_re[n].match(s):
                    cur = names[n]; break
        segs.setdefault(cur, []).append(l)
    fontes = {m['nome']: {} for m in muns}
    notas = {}
    for nome, ls in segs.items():
        if nome is None: continue
        sec = None; buf = {t: [] for t in TIPOS}
        for l in ls:
            s = section_of(l)
            if s: sec = s
            if sec in buf: buf[sec].append(l)
        for t in TIPOS:
            items, seen = [], set()
            blk = buf[t]
            default = next((re.sub(r'^\W*(ENCONTRAD[OA]S?|EXISTE)\W*', '', x.strip().lstrip('✅ ').strip()) for x in blk[1:] if x.strip().startswith('✅')), '')
            for ctx, url in urls_in(blk):
                if url in seen: continue
                seen.add(url)
                items.append({'titulo': (ctx or default or LABEL[t])[:140], 'url': url})
            if items:
                fontes[nome][t] = items; notas[(nome, t)] = nota_de(blk)
    # Fallback por proximidade: serviço true, sem link e PDF sem título de seção
    KW = {'opm': ('opm', 'organismo de politicas', 'secretaria da mulher', 'secretaria municipal da mulher', 'coordenadoria', 'diretoria de politicas'),
          'fundo': ('fundo',), 'conselho': ('conselho municipal', 'conselho dos direitos', 'cmdm', 'comdim'),
          'procuradoria': ('procuradoria',)}
    byname = {m['nome']: m for m in muns}
    for nome, ls in segs.items():
        if nome is None: continue
        for t in TIPOS:
            if not byname[nome]['servicos'].get(t) or t in fontes[nome]: continue
            items, seen = [], set()
            for k, l in enumerate(ls):
                if any(w in norm(l) for w in KW[t]):
                    win = []
                    for x in ls[k:k + 10]:
                        if win and section_of(x) in ('opm', 'fundo', 'conselho', 'procuradoria', 'outro') and section_of(x) != t: break
                        win.append(x)
                    for ctx, url in urls_in(win):
                        if url not in seen:
                            seen.add(url); items.append({'titulo': ctx or LABEL[t], 'url': url})
                    if len(items) >= 3: break
            if items: fontes[nome][t] = items[:3]
    # OPM: PDF validado (autoritativo)
    val = pdf_text(next(os.path.join(ARQ, x) for x in os.listdir(ARQ) if 'validados' in x)).split('\n')
    # entradas "N.​ Nome" com texto e URLs até a próxima entrada
    entries, curn = {}, None
    for l in val:
        m = re.match(r'^\s*\d+\.\W*\s*([^\d].*?)(\s{3,}.*)?$', l)
        if m:
            nm = norm(re.split(r'\s*\(', m.group(1))[0].strip())
            if nm in names: curn = names[nm]; entries.setdefault(curn, [])
        if curn and len(entries[curn]) < 30: entries[curn].append(l)
    for nome, ls in entries.items():
        txt = ' '.join(ls)
        if re.search(r'n[aã]o [eé] opm', norm(txt)): continue
        right = [re.sub(r'^.{0,60}?\s{3,}', '', x) if re.search(r'\s{3,}', x.strip()) else x for x in ls]
        us = urls_in([x.strip() for x in right])
        seen, items = set(), []
        for ctx, url in us:
            if url in seen: continue
            slug = re.sub(r'[^a-z0-9]', '', norm(nome))
            if slug not in re.sub(r'[^a-z0-9]', '', url.lower()):
                continue  # PDF validado é tabela em 2 colunas: descarta links de outro município
            seen.add(url); items.append({'titulo': 'Comprovação de OPM', 'url': url})
        if items: fontes[nome]['opm'] = items  # validado tem prioridade sobre o PDF de análise
    # remove URLs truncadas (prefixo estrito de outra URL do mesmo tipo)
    for f in fontes.values():
        for t, items in f.items():
            f[t] = [x for x in items if not re.match(r'^https?://[^/]+\.(gov|leg|mg)$', x['url']) and not any(o['url'] != x['url'] and o['url'].startswith(x['url']) for o in items)]
    # estrutura final: {fonte, nota, links}; OPM vem da planilha curada (scripts/opm_curado.json)
    curado = json.load(open(os.path.join(ROOT, 'scripts', 'opm_curado.json'), encoding='utf-8'))
    ajustes = json.load(open(os.path.join(ROOT, 'scripts', 'ajustes_manuais.json'), encoding='utf-8'))
    for m in muns:
        f = fontes[m['nome']]
        for t in list(f):
            f[t] = {'fonte': classificar(f[t]), 'nota': notas.get((m['nome'], t), ''), 'links': f[t]}
        if m['nome'] in curado: f['opm'] = curado[m['nome']]
        for t, v in ajustes.get(m['nome'], {}).items():
            if m['servicos'].get(t): f[t] = v
    # relatório
    falt = []
    for m in muns:
        f = fontes[m['nome']]
        for t in TIPOS:
            if m['servicos'].get(t) and t not in f: falt.append((m['nome'], t))
        for t in list(f):
            if not m['servicos'].get(t): print('  (ignorado, serviço false)', m['nome'], t); del f[t]
    print('Serviços true sem link:', len(falt))
    for x in falt: print('  ', *x)
    print('Com link:', {t: sum(1 for f in fontes.values() if t in f) for t in TIPOS},
          '| true:', {t: sum(1 for m in muns if m['servicos'].get(t)) for t in TIPOS})
    if '--write' in sys.argv:
        for m in muns:
            if fontes[m['nome']]: m['fontes'] = fontes[m['nome']]
            else: m.pop('fontes', None)
        json.dump(data, open(JSON, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
        gerar_dados_js(data)
        print('gravado')

if __name__ == '__main__':
    main()
