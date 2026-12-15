#!/usr/bin/env python3
"""Real-tested rebuild of the Serverati feed.

Every published server has been dialled through Xray (not just TCP-checked),
fetched a real URL through the proxy, and had its exit country read from
Cloudflare's trace endpoint. See ci/README.md.
"""
import os, sys, json, base64, re, time, socket, subprocess, asyncio, urllib.parse
import urllib.request, concurrent.futures, collections, datetime, random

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

def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)

# ---------- sources ----------
URI_RE = re.compile(r'(?:vmess|vless|trojan|ss)://[^\s"\'<>\\]+')

def fetch(url):
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=40) as r:
            return url, r.read().decode('utf-8', 'replace')
    except Exception:
        return url, ''

def maybe_b64(txt):
    if '://' in txt:
        return txt
    s = txt.strip()
    try:
        d = base64.b64decode(s + '=' * (-len(s) % 4)).decode('utf-8', 'replace')
        return d if '://' in d else txt
    except Exception:
        return txt

def collect_sources():
    urls = [l.strip() for l in open(SOURCES).read().splitlines()
            if l.strip() and not l.strip().startswith('#')]
    per = {}
    links = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        for url, body in ex.map(fetch, urls):
            if not body:
                per[url] = 0
                continue
            found = URI_RE.findall(maybe_b64(body).replace('&amp;', '&'))
            per[url] = len(found)
            links.extend(found)
    log('sources: %d/%d answered, %d raw links' % (sum(1 for v in per.values() if v), len(urls), len(links)))
    return links, per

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
            return {'kind': 'vmess', 'host': host, 'port': port, 'uri': uri}
        u = urllib.parse.urlparse(uri)
        if u.scheme == 'vless':
            if not UUID.match(u.username or '') or not u.hostname or not u.port:
                return None
            return {'kind': 'vless', 'host': u.hostname, 'port': u.port, 'uri': uri}
        if u.scheme == 'trojan':
            if not u.hostname or not u.port or not u.username:
                return None
            return {'kind': 'trojan', 'host': u.hostname, 'port': u.port, 'uri': uri}
        if u.scheme == 'ss':
            rest = uri[5:].split('#')[0]
            if '@' in rest:
                hp = rest.split('@', 1)[1].split('?')[0].split('/')[0]
                h, p = hp.rsplit(':', 1)
            else:
                dec = b64d(rest.split('?')[0])
                h, p = dec.rsplit('@', 1)[1].rsplit(':', 1)
            return {'kind': 'ss', 'host': h, 'port': int(p), 'uri': uri}
    except Exception:
        return None
    return None

# ---------- tcp prefilter ----------
async def tcp_ping(it, sem, res):
    async with sem:
        t0 = time.time()
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(it['host'], it['port']), 3.0)
            w.close()
            it['tcp'] = max(1, int((time.time() - t0) * 1000))
            res.append(it)
        except Exception:
            pass

def tcp_filter(items):
    async def run():
        sem = asyncio.Semaphore(TCPC)
        res = []
        await asyncio.gather(*[tcp_ping(x, sem, res) for x in items])
        return res
    t0 = time.time()
    res = asyncio.run(run())
    log('tcp: %d of %d open in %.0fs' % (len(res), len(items), time.time() - t0))
    return res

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
    with concurrent.futures.ThreadPoolExecutor(max_workers=40) as ex:
        for it, r in zip(batch, ex.map(one, batch)):
            it['res'] = r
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
        time.sleep(0.4)
        code = curl_code(port, 'https://cp.cloudflare.com/generate_204', 6)
        pr.kill()
        try:
            os.remove(p)
        except Exception:
            pass
        return code == '204'
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        return list(ex.map(one, items))

# ---------- feed ----------
def flag(cc):
    if not cc or len(cc) != 2 or not cc.isalpha():
        return '🏳️'
    return ''.join(chr(0x1F1E6 + ord(ch) - 65) for ch in cc.upper())

def b64e(s):
    return base64.b64encode(s.encode()).decode()

def write_feed(rows, stats, per_source):
    os.makedirs(os.path.join(OUT, 'country'), exist_ok=True)
    os.makedirs(os.path.join(OUT, 'protocol'), exist_ok=True)
    rows.sort(key=lambda r: r[3])
    links = [r[0] for r in rows]
    open(os.path.join(OUT, 'all.txt'), 'w').write(b64e('\n'.join(links)))
    open(os.path.join(OUT, 'fast.txt'), 'w').write(b64e('\n'.join(links[:300])))
    open(os.path.join(OUT, 'clean.txt'), 'w').write(b64e('\n'.join(links[:60])))
    gulf = [r for r in rows if r[1] in ('SA', 'AE', 'KW', 'QA', 'BH', 'OM')]
    open(os.path.join(OUT, 'gulf4.txt'), 'w').write(b64e('\n'.join(r[0] for r in gulf)))
    open(os.path.join(OUT, 'telegram.txt'), 'w').write(b64e(''))
    byc = collections.defaultdict(list)
    byp = collections.defaultdict(list)
    for r in rows:
        byc[r[1]].append(r)
        byp[r[2]].append(r)
    for cc, rs in byc.items():
        open(os.path.join(OUT, 'country', '%s.txt' % cc), 'w').write(b64e('\n'.join(r[0] for r in rs)))
    for p, rs in byp.items():
        open(os.path.join(OUT, 'protocol', '%s.txt' % p), 'w').write(b64e('\n'.join(r[0] for r in rs)))
    json.dump(rows, open(os.path.join(OUT, 'configs.json'), 'w'), ensure_ascii=False)

    countries = []
    for cc, rs in sorted(byc.items(), key=lambda kv: -len(kv[1])):
        ms = [r[3] for r in rs]
        countries.append({'code': cc, 'flag': flag(cc), 'count': len(rs), 'total': len(rs),
                          'best': min(ms), 'avg': int(sum(ms) / len(ms)), 'clean': 0, 'tg': 0,
                          'protocols': sorted({r[2] for r in rs})})
    protocols = []
    for p, rs in sorted(byp.items(), key=lambda kv: -len(kv[1])):
        protocols.append({'name': p, 'count': len(rs), 'total': len(rs), 'best': min(r[3] for r in rs)})
    data = {'updated': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
            'duration_sec': stats.get('duration', 0),
            'stats': {'raw': stats['raw'], 'unique': stats['unique'], 'tested': stats['tested'],
                      'tcp_alive': stats['tcp_alive'], 'alive': len(rows), 'clean': len(links[:60]),
                      'countries': len(countries), 'telegram_alive': 0},
            'files': {'all': len(rows), 'fast': min(300, len(rows)), 'clean': len(links[:60]),
                      'gulf4': len(gulf), 'telegram': 0},
            'countries': countries, 'protocols': protocols,
            'sources': {k: v for k, v in per_source.items() if v}, 'sources_alive': {},
            'test_mode': 'real',
            'real_test': {'method': 'xray real delay + exit country', 'verified': 'https' if VERIFY_HTTPS else 'http',
                          'tested': stats['tested'], 'passed': stats['passed']},
            'udp_test': None}
    json.dump(data, open(os.path.join(OUT, 'data.json'), 'w'), ensure_ascii=False, indent=1)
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

def main():
    t0 = time.time()
    links, per_source = collect_sources()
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
        items.append(it)
    unique = len(items)
    if unique > MAXU:
        items = items[:MAXU]
    log('unique: %d, testing %d' % (unique, len(items)))
    alive = tcp_filter(items)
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
    rows = [[it['uri'], it['res'].get('loc') or 'XX', it['kind'],
             it['res'].get('ms') or it.get('tcp') or 9999, 'github'] for it in final]
    stats = {'raw': len(links), 'unique': unique, 'tested': len(cand), 'tcp_alive': len(alive),
             'passed': len(passed), 'duration': int(time.time() - t0)}
    data = write_feed(rows, stats, per_source)
    log('published %d servers in %d countries' % (data['stats']['alive'], data['stats']['countries']))

if __name__ == '__main__':
    main()
