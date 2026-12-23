#!/usr/bin/env python3
"""Real-tested rebuild of the Serverati feed.

Every published server has been dialled through Xray (not just TCP-checked),
fetched a real URL through the proxy, and had its exit country read from
Cloudflare's trace endpoint. See ci/README.md.
"""
import os, sys, json, base64, re, time, socket, subprocess, asyncio, urllib.parse
import urllib.request, concurrent.futures, collections, datetime, random, hashlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XRAY = os.environ.get('XRAY', 'xray')
OUT = os.environ.get('OUT', os.path.join(ROOT, 'out'))
MAXU = int(os.environ.get('MAX_UNIQUE', '20000'))
TCPC = int(os.environ.get('TCP_CONC', '900'))
CAP = int(os.environ.get('REAL_CAP', '6000'))
VERIFY_HTTPS = os.environ.get('HTTPS_VERIFY', '1') == '1'
SOURCES = os.environ.get('SOURCES_FILE', os.path.join(ROOT, 'sources.txt'))
BASE_PORT = 31000
TMP = os.environ.get('TMPDIR', '/tmp')
USE_STATE = os.environ.get('USE_STATE', '0') == '1'
STATE_DB = os.environ.get('STATE_DB', os.path.join(ROOT, 'state', 'collector.db'))
POOL = int(os.environ.get('POOL_CAP', str(max(CAP * 8, 6000))))
EXPLORE = float(os.environ.get('EXPLORE', '0.05'))
VANTAGE = os.environ.get('VANTAGE', 'github-us')
GEO = os.environ.get('GEO_RESOLVE', '1') == '1'
GEO_TIEBREAK = os.environ.get('GEO_TIEBREAK', '1') == '1'
try:
    import state as st
except Exception:
    st = None

# Country hint from remarks / source paths. pycountry is optional: without it,
# only the common fallback codes are recognised.
try:
    import pycountry
    ISO2 = {c.alpha_2 for c in pycountry.countries}
    NAME2CC = {c.name.lower(): c.alpha_2 for c in pycountry.countries}
except Exception:
    ISO2 = set('US DE NL GB FR CA AU JP KR SG HK TW IN BR RU UA PL RO CZ GR ES IT '
               'CH AT SE NO DK FI IE IS TR IR IQ IL AE SA EG QA KW OM BH JO MA DZ '
               'TN LY PK BD LK NP ID MY TH VN PH CN KZ GE AM AZ'.split())
    NAME2CC = {'egypt': 'EG', 'saudi arabia': 'SA', 'united arab emirates': 'AE',
               'qatar': 'QA', 'kuwait': 'KW', 'oman': 'OM', 'bahrain': 'BH',
               'jordan': 'JO', 'iraq': 'IQ', 'turkey': 'TR', 'iran': 'IR'}
CC_BLOCK = {'SS', 'CF', 'WS', 'NA'}
FLAG_RE = re.compile(r'[\U0001F1E6-\U0001F1FF]{2}')
CC_TOKEN_RE = re.compile(r'(?:^|[\s\[\(\|_\-])([A-Z]{2})(?:$|[\s\]\)\|_\-])')

def claim_cc(text):
    if not text:
        return None
    text = str(text)
    m = FLAG_RE.search(text)
    if m:
        cc = ''.join(chr(ord(ch) - 0x1F1E6 + 65) for ch in m.group(0))
        if cc in ISO2:
            return cc
    for m in CC_TOKEN_RE.finditer(text[:120].upper()):
        if m.group(1) in ISO2 and m.group(1) not in CC_BLOCK:
            return m.group(1)
    return None

def source_cc(url):
    path = urllib.parse.urlparse(url).path
    m = re.search(r'/(?:Countries|Splitted-By-Country)/([A-Za-z]{2})\.txt$', path)
    if m and m.group(1).upper() in ISO2:
        return m.group(1).upper()
    stem = os.path.basename(path)
    if stem.endswith('.txt'):
        stem = stem[:-4]
    return NAME2CC.get(stem.replace('_', ' ').lower())

def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)

# ---------- sources ----------
URI_RE = re.compile(r'(?<![A-Za-z0-9+.-])(?:vmess|vless|trojan|ss)://[^\s"\'<>\\]+')
B64_RE = re.compile(r'[A-Za-z0-9+/=_-]{80,}')

def fetch(url):
    """Fetch a source with two attempts. A single timeout drops ~8% of sources."""
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=40) as r:
                return url, r.read().decode('utf-8', 'replace')
        except Exception:
            if attempt == 0:
                time.sleep(1)
    return url, ''

def b64_try(txt):
    s = re.sub(r'\s+', '', txt)
    if not (20 <= len(s) <= 8000000):
        return None
    pad = s + '=' * (-len(s) % 4)
    fns = ((base64.urlsafe_b64decode, base64.b64decode)
           if ('-' in s or '_' in s) else (base64.b64decode,))
    for fn in fns:
        try:
            d = fn(pad).decode('utf-8', 'replace')
        except Exception:
            continue
        if '://' in d:
            return d
    return None

def maybe_b64(txt):
    if '://' in txt:
        return txt
    return b64_try(txt) or txt

def expand_body(body):
    """Proxy URIs from plain text, HTML, and base64 blobs embedded in it.

    Many sources publish a base64 subscription blob inside an HTML page. The
    whole-body decode misses those, so the audit and the collector would see
    different supply (39k raw links on the 2026-12-15 snapshot).
    """
    body = body.replace('&amp;', '&')
    found = URI_RE.findall(body)
    whole = maybe_b64(body)
    if whole is not body:
        found.extend(URI_RE.findall(whole))
    else:
        for tok in B64_RE.findall(body):
            dec = b64_try(tok)
            if dec:
                found.extend(URI_RE.findall(dec))
    return list(dict.fromkeys(found))

def collect_sources():
    urls = [l.strip().lstrip('\ufeff') for l in open(SOURCES, encoding='utf-8').read().splitlines()
            if l.strip() and not l.strip().startswith('#')]
    per = {}
    links = []
    link_source = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        for url, body in ex.map(fetch, urls):
            if not body:
                per[url] = 0
                continue
            found = expand_body(body)
            per[url] = len(found)
            links.extend(found)
            for u in found:
                link_source.setdefault(u, url)
    log('sources: %d/%d answered, %d raw links' % (sum(1 for v in per.values() if v), len(urls), len(links)))
    return links, per, link_source

# ---------- uri -> xray outbound ----------
def b64d(s):
    s = s.strip()
    return base64.b64decode(s + '=' * (-len(s) % 4)).decode('utf-8', 'replace')

def stream(net, sec, q):
    net = (net or 'tcp').lower() or 'tcp'
    sec = (sec or 'none').lower()
    ss = {'network': net}
    if sec in ('tls', 'reality'):
        ss['security'] = sec
        tls = {'serverName': q.get('sni') or q.get('host') or ''}
        if q.get('alpn'):
            tls['alpn'] = [a for a in q['alpn'].split(',') if a]
        if q.get('fp'):
            tls['fingerprint'] = q['fp']
        if q.get('allowinsecure') in ('1', 'true', 'True'):
            tls['allowInsecure'] = True
        if sec == 'tls':
            ss['tlsSettings'] = tls
        else:
            r = {'serverName': tls['serverName'], 'publicKey': q.get('pbk', ''),
                 'shortId': q.get('sid', ''), 'spiderX': q.get('spx', '/')}
            if q.get('fp'):
                r['fingerprint'] = q['fp']
            ss['realitySettings'] = r
    if net == 'ws':
        w = {'path': q.get('path') or '/', 'headers': {}}
        if q.get('host'):
            w['headers']['Host'] = q['host']
        ss['wsSettings'] = w
    elif net == 'grpc':
        ss['grpcSettings'] = {'serviceName': q.get('serviceName') or (q.get('path') or '').lstrip('/')}
    elif net in ('xhttp', 'splithttp'):
        ss['network'] = 'xhttp'
        x = {'path': q.get('path') or '/', 'mode': q.get('mode') or 'auto'}
        if q.get('host'):
            x['host'] = q['host']
        ss['xhttpSettings'] = x
    elif net in ('http', 'h2'):
        ss['network'] = 'http'
        h = {'path': q.get('path') or '/'}
        if q.get('host'):
            h['host'] = [x for x in q['host'].split(',') if x]
        ss['httpSettings'] = h
    elif net == 'kcp':
        ss['kcpSettings'] = {'seed': q.get('seed', '')}
    return ss

def outbound(uri):
    if uri.startswith('vmess://'):
        j = json.loads(b64d(uri[8:]))
        q = {'sni': j.get('sni') or '', 'host': j.get('host') or '', 'path': j.get('path') or '/',
             'alpn': j.get('alpn') or '', 'fp': j.get('fp') or ''}
        net = j.get('net') or 'tcp'
        sec = 'tls' if j.get('tls') == 'tls' else 'none'
        return {'protocol': 'vmess', 'settings': {'vnext': [{'address': j['add'], 'port': int(j['port']),
                'users': [{'id': j['id'], 'alterId': int(j.get('aid') or 0), 'security': 'auto'}]}]},
                'streamSettings': stream(net, sec, q)}
    if uri.startswith('ss://'):
        rest = uri[5:].split('#')[0]
        if '@' in rest:
            user, hp = rest.split('@', 1)
            hp = hp.split('?')[0].split('/')[0]
            h, p = hp.rsplit(':', 1)
            user = urllib.parse.unquote(user)
            m, pw = user.split(':', 1) if ':' in user else b64d(user).split(':', 1)
        else:
            dec = b64d(rest.split('?')[0])
            mp, hp = dec.rsplit('@', 1)
            h, p = hp.rsplit(':', 1)
            m, pw = mp.split(':', 1)
        return {'protocol': 'shadowsocks', 'settings': {'servers': [{'address': h, 'port': int(p),
                'method': m, 'password': pw}]}}
    u = urllib.parse.urlparse(uri)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
    if u.scheme == 'vless':
        return {'protocol': 'vless', 'settings': {'vnext': [{'address': u.hostname, 'port': u.port,
                'users': [{'id': u.username, 'encryption': 'none', 'flow': q.get('flow', '')}]}]},
                'streamSettings': stream(q.get('type', 'tcp'), q.get('security', 'none'), q)}
    if u.scheme == 'trojan':
        return {'protocol': 'trojan', 'settings': {'servers': [{'address': u.hostname, 'port': u.port,
                'password': urllib.parse.unquote(u.username or '')}]},
                'streamSettings': stream(q.get('type', 'tcp'), q.get('security', 'tls'), q)}
    raise ValueError('unsupported scheme')

UUID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')

def parse(uri):
    try:
        if uri.startswith('vmess://'):
            j = json.loads(b64d(uri[8:]))
            if not UUID.match(str(j.get('id', ''))):
                return None
            host, port = str(j.get('add') or ''), int(j.get('port') or 0)
            if not host or not port:
                return None
            return {'kind': 'vmess', 'host': host, 'port': port, 'uri': uri,
                    'cred': str(j.get('id') or ''), 'remark': str(j.get('ps') or '')}
        u = urllib.parse.urlparse(uri)
        if u.scheme == 'vless':
            if not UUID.match(u.username or '') or not u.hostname or not u.port:
                return None
            return {'kind': 'vless', 'host': u.hostname, 'port': u.port, 'uri': uri,
                    'cred': u.username or '',
                    'remark': urllib.parse.unquote(u.fragment or '')}
        if u.scheme == 'trojan':
            if not u.hostname or not u.port or not u.username:
                return None
            return {'kind': 'trojan', 'host': u.hostname, 'port': u.port, 'uri': uri,
                    'cred': urllib.parse.unquote(u.username or ''),
                    'remark': urllib.parse.unquote(u.fragment or '')}
        if u.scheme == 'ss':
            rest = uri[5:].split('#')[0]
            if '@' in rest:
                hp = rest.split('@', 1)[1].split('?')[0].split('/')[0]
                h, p = hp.rsplit(':', 1)
                cred = rest.split('@', 1)[0]
            else:
                dec = b64d(rest.split('?')[0])
                h, p = dec.rsplit('@', 1)[1].rsplit(':', 1)
                cred = dec.rsplit('@', 1)[0]
            return {'kind': 'ss', 'host': h, 'port': int(p), 'uri': uri,
                    'cred': cred,
                    'remark': urllib.parse.unquote(uri.split('#', 1)[1] if '#' in uri else '')}
    except Exception:
        return None
    return None

# ---------- tcp prefilter ----------
async def tcp_ping(it, sem, out, idx):
    async with sem:
        it['tcp_checked'] = True
        t0 = time.time()
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(it['host'], it['port']), 3.0)
            w.close()
            it['tcp'] = max(1, int((time.time() - t0) * 1000))
            out[idx] = it
        except Exception:
            pass

def tcp_filter(items, chunk=4000, need=None):
    """TCP-prefilter in chunks, preserving order. Stops when `need` are open.

    Chunking bounds the number of in-flight sockets. A single 18k gather can
    stall on a constrained network and eat the whole job.
    """
    out = []
    for i in range(0, len(items), chunk):
        part = items[i:i + chunk]
        out.extend(asyncio.run(tcp_batch(part)))
        log('tcp: %d/%d chunks, %d open' % (min(i + chunk, len(items)), len(items), len(out)))
        if need and len(out) >= need:
            break
    return out

async def tcp_batch(items):
    sem = asyncio.Semaphore(TCPC)
    out = [None] * len(items)
    await asyncio.gather(*[tcp_ping(x, sem, out, i) for i, x in enumerate(items)])
    return [x for x in out if x is not None]

# ---------- real test ----------
def build_cfg(batch):
    cfg = {'log': {'loglevel': 'none'}, 'inbounds': [], 'outbounds': [], 'routing': {'rules': []}}
    ports = {}
    for i, it in enumerate(batch):
        port = BASE_PORT + i
        try:
            ob = outbound(it['uri'])
        except Exception:
            it['res'] = {'ok': False, 'err': 'convert'}
            continue
        tag = 'o%d' % i
        cfg['inbounds'].append({'tag': 'i%d' % i, 'listen': '127.0.0.1', 'port': port,
                                'protocol': 'socks', 'settings': {'udp': False}})
        ob['tag'] = tag
        cfg['outbounds'].append(ob)
        cfg['routing']['rules'].append({'type': 'field', 'inboundTag': ['i%d' % i], 'outboundTag': tag})
        ports[it['uri']] = port
    return cfg, ports

def startable(batch):
    if not batch:
        return []
    cfg, ports = build_cfg(batch)
    p = os.path.join(TMP, 'batch.json')
    json.dump(cfg, open(p, 'w'))
    chk = subprocess.run([XRAY, 'run', '-test', '-c', p], capture_output=True, text=True)
    if chk.returncode == 0:
        return batch
    m = re.search(r'with tag (o\d+)', chk.stderr)
    if m and int(m.group(1)[1:]) < len(batch):
        i = int(m.group(1)[1:])
        batch[i]['res'] = {'ok': False, 'err': 'invalid'}
        return startable([it for j, it in enumerate(batch) if j != i])
    if len(batch) == 1:
        batch[0]['res'] = {'ok': False, 'err': 'invalid'}
        return []
    h = len(batch) // 2
    return startable(batch[:h]) + startable(batch[h:])

def curl_code(port, url, timeout=5):
    try:
        cp = subprocess.run(['curl', '-sS', '-o', '/dev/null', '-w', '%{http_code}', '--socks5-hostname',
                             '127.0.0.1:%d' % port, '--max-time', str(timeout), url],
                            capture_output=True, text=True, timeout=timeout + 3)
        return cp.stdout.strip()
    except Exception:
        return ''

def curl_through(port, url, timeout=5):
    t0 = time.time()
    try:
        cp = subprocess.run(['curl', '-sS', '--socks5-hostname', '127.0.0.1:%d' % port,
                             '--max-time', str(timeout), url], capture_output=True, text=True, timeout=timeout + 3)
        return cp.stdout or '', int((time.time() - t0) * 1000)
    except Exception:
        return '', None

def real_batch(batch):
    batch = startable(batch)
    if not batch:
        return
    cfg, ports = build_cfg(batch)
    p = os.path.join(TMP, 'batch.json')
    json.dump(cfg, open(p, 'w'))
    proc = subprocess.Popen([XRAY, 'run', '-c', p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    ready = set()
    while time.time() - t0 < 10 and len(ready) < len(ports):
        if proc.poll() is not None:
            break
        for u, pt in ports.items():
            if u in ready:
                continue
            try:
                c = socket.create_connection(('127.0.0.1', pt), 0.1)
                c.close()
                ready.add(u)
            except Exception:
                pass
        if len(ready) < len(ports):
            time.sleep(0.1)
    if proc.poll() is not None:
        for it in batch:
            it.setdefault('res', {'ok': False, 'err': 'xray-start'})
        return
    def one(it):
        uri = it['uri']
        if uri not in ready:
            return {'ok': False, 'err': 'notlistening'}
        body, ms = curl_through(ports[uri], 'http://cp.cloudflare.com/cdn-cgi/trace', 4)
        if 'loc=' in body and 'ip=' in body:
            loc = [l.split('=')[1] for l in body.splitlines() if l.startswith('loc=')][0]
            ip = [l.split('=')[1] for l in body.splitlines() if l.startswith('ip=')][0]
            return {'ok': True, 'ms': ms, 'loc': loc, 'ip': ip}
        return {'ok': False, 'err': 'no-trace'}
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=40) as ex:
            for it, r in zip(batch, ex.map(one, batch)):
                it['res'] = r
    finally:
        proc.kill()

def https_verify(items):
    def free_port():
        s = socket.socket()
        s.bind(('127.0.0.1', 0))
        p = s.getsockname()[1]
        s.close()
        return p
    def one(it):
        port = free_port()
        cfg = {'log': {'loglevel': 'none'},
               'inbounds': [{'tag': 'i', 'listen': '127.0.0.1', 'port': port, 'protocol': 'socks', 'settings': {'udp': False}}],
               'outbounds': [], 'routing': {'rules': [{'type': 'field', 'inboundTag': ['i'], 'outboundTag': 'o'}]}}
        try:
            ob = outbound(it['uri'])
        except Exception:
            return False
        ob['tag'] = 'o'
        cfg['outbounds'] = [ob]
        p = os.path.join(TMP, 'h%d.json' % port)
        json.dump(cfg, open(p, 'w'))
        pr = subprocess.Popen([XRAY, 'run', '-c', p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while time.time() - t0 < 2:
            try:
                socket.create_connection(('127.0.0.1', port), 0.1).close()
                break
            except OSError:
                time.sleep(0.05)
        code = curl_code(port, 'https://cp.cloudflare.com/generate_204', 6)
        pr.kill()
        try:
            os.remove(p)
        except Exception:
            pass
        return code == '204'
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        return list(ex.map(one, items))

# ---------- country attribution ----------
# A published row's country is the country of the IP the config actually exits
# with, resolved from independent sources instead of the config's name:
#   1) ip-api.com batch on the exit IP (100 IPs per request)
#   2) Cloudflare's own geo, read in-band from the trace through the proxy
#   3) when those two disagree, ipwho.is for that IP only (then RDAP if it fails)
# Two agreeing sources win. A row nobody can place is labelled XX and kept out
# of the per-country files instead of being guessed from its name.

def _post(url, data, timeout=30):
    req = urllib.request.Request(url, data=json.dumps(data).encode(),
                                 headers={'Content-Type': 'application/json',
                                          'User-Agent': 'v2-collector/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def _get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={'User-Agent': 'v2-collector/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def geo_batch(ips):
    """ip-api batch: {ip: cc}. Failed batches are retried; a missing ip stays absent."""
    out = {}
    if not ips:
        return out
    batches = [ips[i:i + 100] for i in range(0, len(ips), 100)]
    for n, chunk in enumerate(batches):
        for attempt in range(3):
            try:
                arr = _post('http://ip-api.com/batch?fields=status,query,countryCode', chunk)
                for row in arr:
                    if row.get('status') == 'success' and row.get('countryCode'):
                        out[row['query']] = row['countryCode']
                break
            except Exception as e:
                if attempt == 2:
                    log('  geo: batch %d/%d failed: %s' % (n + 1, len(batches), e))
                else:
                    time.sleep(8 + attempt * 7)
        if n + 1 < len(batches):
            time.sleep(4.5)          # free tier: 15 requests per minute
    return out

def geo_tiebreak(ip):
    """One independent lookup for an IP two sources disagree about."""
    try:
        j = _get_json('https://ipwho.is/%s' % ip, 12)
        cc = j.get('country_code')
        if j.get('success') and cc:
            return cc
    except Exception:
        pass
    try:
        for host in ('rdap.arin.net', 'rdap.db.ripe.net'):
            try:
                j = _get_json('https://%s/registry/ip/%s' % (host, ip), 12)
                if j.get('country'):
                    return j['country']
            except Exception:
                continue
    except Exception:
        pass
    return None

def _valid_cc(cc):
    return cc if (cc and len(cc) == 2 and cc.isalpha() and cc != 'XX') else None


def resolve_countries(rows, exit_ip_of):
    """rows: [uri, cf_cc, kind, ms, source, tier] -> same rows with verified cc."""
    if not GEO:
        log('geo: disabled, keeping the trace country')
        return rows
    ips = sorted({exit_ip_of.get(r[0]) for r in rows if exit_ip_of.get(r[0])})
    log('geo: resolving %d unique exit IPs' % len(ips))
    ipa = geo_batch(ips)
    log('geo: ip-api answered %d/%d' % (len(ipa), len(ips)))

    cf_of = {}
    for r in rows:
        ip = exit_ip_of.get(r[0])
        if ip:
            cf_of.setdefault(ip, _valid_cc(r[1]))
    need = [ip for ip in ips if ipa.get(ip) and cf_of.get(ip) and ipa[ip] != cf_of[ip]]
    log('geo: %d IPs where ip-api and the trace disagree' % len(need))

    tie = {}
    if need and GEO_TIEBREAK:
        for n, ip in enumerate(need):
            cc = geo_tiebreak(ip)
            if cc:
                tie[ip] = cc
            if n + 1 < len(need):
                time.sleep(0.7)
        log('geo: tiebreak answered %d/%d' % (len(tie), len(need)))
        if not tie:
            log('geo: TIEBREAK UNAVAILABLE — keeping the in-band trace country for those %d IPs' % len(need))

    out = []
    unresolved = three_way = 0
    changed = 0
    for r in rows:
        ip = exit_ip_of.get(r[0])
        a = ipa.get(ip) if ip else None
        cf = _valid_cc(r[1])
        if a and cf:
            if a == cf:
                cc = a
            elif ip in tie:
                t = tie[ip]
                if t in (a, cf):
                    cc = t
                else:
                    cc = None          # three sources, three answers: unknown
                    three_way += 1
            else:
                cc = cf                # no tiebreak answer: in-band measurement stands
        elif a:
            cc = a
        elif cf:
            cc = cf
        else:
            cc = None
        if cc is None:
            cc = 'XX'
            unresolved += 1
        if cc != r[1]:
            changed += 1
        out.append([r[0], cc] + list(r[2:]))
    log('geo: %d rows relabelled, %d unresolved (XX), %d three-way splits'
        % (changed, unresolved, three_way))
    return out

# ---------- feed ----------
def flag(cc):
    if not cc or len(cc) != 2 or not cc.isalpha():
        return '🏳️'
    return ''.join(chr(0x1F1E6 + ord(ch) - 65) for ch in cc.upper())

def b64e(s):
    return base64.b64encode(s.encode()).decode()

def display_name(uri, cc):
    """Rewrite a config's displayed name so it starts with its verified country."""
    if not cc or cc == 'XX' or len(cc) != 2 or not cc.isalpha():
        return uri
    fl = flag(cc)
    try:
        if uri.startswith('vmess://'):
            o = json.loads(b64d(uri[len('vmess://'):]))
            orig = FLAG_RE.sub('', str(o.get('ps') or '')).strip(' ·-|')
            o['ps'] = ('%s %s · %s' % (fl, cc, orig)) if orig else ('%s %s' % (fl, cc))
            return 'vmess://' + base64.b64encode(
                json.dumps(o, ensure_ascii=False).encode('utf-8')).decode()
        base, _, frag = uri.partition('#')
        orig = FLAG_RE.sub('', urllib.parse.unquote(frag)).strip(' ·-|') if frag else ''
        name = ('%s %s · %s' % (fl, cc, orig)) if orig else ('%s %s' % (fl, cc))
        return base + '#' + urllib.parse.quote(name, safe='')
    except Exception:
        return uri


def write_feed(rows, stats, per_source, state_stats=None):
    state_stats = state_stats or {}
    os.makedirs(os.path.join(OUT, 'country'), exist_ok=True)
    os.makedirs(os.path.join(OUT, 'protocol'), exist_ok=True)
    rows.sort(key=lambda r: r[3])
    for r in rows:
        r[0] = display_name(r[0], r[1])
    links = [r[0] for r in rows]
    open(os.path.join(OUT, 'all.txt'), 'w', encoding='utf-8').write(b64e('\n'.join(links)))
    open(os.path.join(OUT, 'fast.txt'), 'w', encoding='utf-8').write(b64e('\n'.join(links[:300])))
    open(os.path.join(OUT, 'clean.txt'), 'w', encoding='utf-8').write(b64e('\n'.join(links[:60])))
    stable = [r for r in rows if len(r) > 5 and r[5] == 'stable']
    open(os.path.join(OUT, 'stable.txt'), 'w', encoding='utf-8').write(b64e('\n'.join(r[0] for r in stable)))
    gulf = [r for r in rows if r[1] in ('SA', 'AE', 'KW', 'QA', 'BH', 'OM')]
    open(os.path.join(OUT, 'gulf4.txt'), 'w', encoding='utf-8').write(b64e('\n'.join(r[0] for r in gulf)))
    open(os.path.join(OUT, 'telegram.txt'), 'w', encoding='utf-8').write(b64e(''))
    byc = collections.defaultdict(list)
    byp = collections.defaultdict(list)
    for r in rows:
        if r[1] and r[1] != 'XX':
            byc[r[1]].append(r)
        byp[r[2]].append(r)
    for cc, rs in byc.items():
        open(os.path.join(OUT, 'country', '%s.txt' % cc), 'w', encoding='utf-8').write(b64e('\n'.join(r[0] for r in rs)))
    for p, rs in byp.items():
        open(os.path.join(OUT, 'protocol', '%s.txt' % p), 'w', encoding='utf-8').write(b64e('\n'.join(r[0] for r in rs)))
    json.dump(rows, open(os.path.join(OUT, 'configs.json'), 'w', encoding='utf-8'), ensure_ascii=False)

    countries = []
    for cc, rs in sorted(byc.items(), key=lambda kv: -len(kv[1])):
        ms = [r[3] for r in rs]
        s = state_stats.get(cc, {})
        countries.append({'code': cc, 'flag': flag(cc), 'count': len(rs), 'total': len(rs),
                          'best': min(ms), 'avg': int(sum(ms) / len(ms)), 'clean': 0, 'tg': 0,
                          'supply': s.get('supply', len(rs)),
                          'tested': s.get('tested', len(rs)),
                          'verified': s.get('verified', len(rs)),
                          'stable': s.get('stable', 0),
                          'last_ok': s.get('last_ok'),
                          'protocols': sorted({r[2] for r in rs})})
    protocols = []
    for p, rs in sorted(byp.items(), key=lambda kv: -len(kv[1])):
        protocols.append({'name': p, 'count': len(rs), 'total': len(rs), 'best': min(r[3] for r in rs)})
    sha = hashlib.sha256()
    for uri in sorted(links):
        sha.update(uri.encode())
        sha.update(b'\n')
    feed_sha = sha.hexdigest()
    data = {'updated': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
            'duration_sec': stats.get('duration', 0),
            'feed_sha256': feed_sha,
            'tiers': {'stable': len(stable),
                      'verified': max(0, len(rows) - len(stable)),
                      'reachable': max(0, stats.get('tcp_alive', 0) - len(rows))},
            'stats': {'raw': stats['raw'], 'unique': stats['unique'], 'tested': stats['tested'],
                      'tcp_alive': stats['tcp_alive'], 'alive': len(rows), 'clean': len(links[:60]),
                      'countries': len(countries), 'telegram_alive': 0,
                      'stable': len(stable),
                      'state_nodes': stats.get('state_nodes', 0),
                      'state_tested': stats.get('state_tested', 0),
                      'state_verified': stats.get('state_verified', 0)},
            'files': {'all': len(rows), 'fast': min(300, len(rows)), 'clean': len(links[:60]),
                      'stable': len(stable), 'gulf4': len(gulf), 'telegram': 0},
            'countries': countries, 'protocols': protocols,
            'sources': {k: v for k, v in per_source.items() if v}, 'sources_alive': {},
            'test_mode': 'real',
            'real_test': {'method': 'xray real delay + exit country', 'verified': 'https' if VERIFY_HTTPS else 'http',
                          'tested': stats['tested'], 'passed': stats['passed']},
            'udp_test': None}
    json.dump(data, open(os.path.join(OUT, 'data.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    # page
    page = open(os.path.join(ROOT, 'docs', 'index.html'), encoding='utf-8').read()
    page = re.sub(r"const RAW = new URLSearchParams\(location\.search\)\.get\('raw'\) \|\| `[^`]*`;",
                  "const RAW = new URLSearchParams(location.search).get('raw') || './';", page)
    open(os.path.join(OUT, 'index.html'), 'w', encoding='utf-8').write(page)
    for extra in ('manifest.json', 'icon.svg'):
        src = os.path.join(ROOT, 'docs', extra)
        if os.path.exists(src):
            open(os.path.join(OUT, extra), 'wb').write(open(src, 'rb').read())
    return data

def add_verified_pool(conn, rows, now, exit_ip_of, cap=2000):
    """Add verified/stable nodes that passed in the last 24h to this run's rows.

    The country is re-resolved from the exit IP the node was last seen on; the
    name/source hint is only a last resort for nodes that never recorded one.
    """
    by_uri = {r[0]: r for r in rows}
    cutoff = int(now) - 24 * 3600
    for r in conn.execute(
            """SELECT uri, scheme, COALESCE(exit_cc, 'XX') AS cc,
                      COALESCE(latency_ms, 9999) AS ms, source, tier, exit_ip
               FROM nodes
               WHERE tier IN ('verified','stable') AND last_ok >= ?
               ORDER BY latency_ms LIMIT ?""", (cutoff, cap)):
        if r['uri'] not in by_uri:
            by_uri[r['uri']] = [r['uri'], r['cc'], r['scheme'], r['ms'],
                                r['source'] or VANTAGE, r['tier']]
            if r['exit_ip']:
                exit_ip_of[r['uri']] = r['exit_ip']
    out, seen = [], set()
    for r in by_uri.values():
        key = r[0].split('#')[0]
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out

def main():
    t0 = time.time()
    links, per_source, link_source = collect_sources()
    random.seed(int(os.environ.get('SEED', '7')))
    random.shuffle(links)
    seen = set()
    items = []
    for u in links:
        it = parse(u)
        if not it:
            continue
        k = u.split('#')[0]
        if k in seen:
            continue
        seen.add(k)
        it['key'] = k
        it['scheme'] = it['kind']
        it['source'] = link_source.get(u)
        it['claimed_cc'] = claim_cc(it.get('remark')) or source_cc(it.get('source') or '')
        it['cred_hash'] = hashlib.sha1((it.get('cred') or '').encode()).hexdigest()[:10]
        it['endpoint'] = '%s|%s|%s|%s' % (it['kind'], it['host'].lower(), it['port'], it['cred_hash'])
        items.append(it)
    unique = len(items)
    if MAXU > 0 and unique > MAXU:
        items = items[:MAXU]
    log('unique: %d, parsed: %d' % (unique, len(items)))

    conn = None
    if USE_STATE:
        if st is None:
            raise SystemExit('USE_STATE=1 but ci/state.py is missing')
        conn = st.connect(STATE_DB)
        st.upsert_many(conn, items)
        pool = [dict(r) for r in st.pick(conn, budget=POOL, now=int(time.time()),
                                         quota=3, gap_quota=10, explore=EXPLORE)]
        for it in pool:
            it['kind'] = it['scheme']
        log('state: %d due candidates, pool %d' % (len(pool), POOL))
        alive = tcp_filter(pool, need=CAP)
        alive_keys = {it['key'] for it in alive}
        for it in pool:
            if it.get('tcp_checked') and it['key'] not in alive_keys:
                st.record(conn, it['key'], ok=False, now=int(time.time()),
                          vantage=VANTAGE, error='tcp', commit=False)
        conn.commit()
        # Keep water-filling order: alive inherits the country-diverse pool order.
        cand = alive[:CAP]
    else:
        alive = tcp_filter(items, need=CAP)
        random.shuffle(alive)
        cand = alive[:CAP]
    log('real-testing %d candidates' % len(cand))
    done = 0
    for i in range(0, len(cand), 50):
        real_batch(cand[i:i + 50])
        done += 50
        ok = sum(1 for it in cand[:done] if it.get('res', {}).get('ok'))
        log('real: %d/%d tested, %d pass' % (min(done, len(cand)), len(cand), ok))
    passed = [it for it in cand if it.get('res', {}).get('ok')]
    log('real test passed %d of %d' % (len(passed), len(cand)))
    if VERIFY_HTTPS:
        v = https_verify(passed)
        final = [it for it, ok in zip(passed, v) if ok]
        log('https verified %d of %d' % (len(final), len(passed)))
    else:
        final = passed
    exit_ip_of = {}
    for it in final:
        ip = it['res'].get('ip')
        if ip:
            exit_ip_of[it['uri']] = ip
    rows = [[it['uri'], it['res'].get('loc') or 'XX', it['kind'],
             it['res'].get('ms') or it.get('tcp') or 9999,
             it.get('source') or VANTAGE,
             it.get('tier') or 'verified'] for it in final]

    # Publish the verified pool, not only this run's passes. A node that passed
    # 20 hours ago is still verified; dropping it between runs is why the old
    # feed shrank back to a few hundred nodes every 3 hours.
    state_stats = None
    state_nodes = state_tested = state_verified = 0
    if conn is not None:
        now = int(time.time())
        final_keys = {it['key'] for it in final}
        for it in cand:
            ok = it['key'] in final_keys
            res = it.get('res', {})
            it['tier'] = st.record(conn, it['key'], ok=ok, now=now,
                                   latency_ms=res.get('ms') or it.get('tcp'),
                                   exit_ip=res.get('ip'), exit_cc=res.get('loc'),
                                   vantage=VANTAGE,
                                   error=None if ok else (res.get('err') or 'https'),
                                   commit=False)
        conn.commit()
        state_stats = {r['cc']: r for r in st.country_stats(conn)}
        state_nodes = conn.execute('SELECT COUNT(*) FROM nodes').fetchone()[0]
        state_tested = conn.execute('SELECT COUNT(*) FROM nodes WHERE last_tested IS NOT NULL').fetchone()[0]
        state_verified = conn.execute(
            "SELECT COUNT(*) FROM nodes WHERE tier IN ('verified','stable')").fetchone()[0]

        rows = add_verified_pool(conn, rows, now, exit_ip_of)

    rows = resolve_countries(rows, exit_ip_of)

    stats = {'raw': len(links), 'unique': unique, 'tested': len(cand), 'tcp_alive': len(alive),
             'passed': len(passed), 'duration': int(time.time() - t0),
             'state_nodes': state_nodes, 'state_tested': state_tested,
             'state_verified': state_verified}
    data = write_feed(rows, stats, per_source, state_stats)
    log('published %d servers in %d countries' % (data['stats']['alive'], data['stats']['countries']))

if __name__ == '__main__':
    main()
