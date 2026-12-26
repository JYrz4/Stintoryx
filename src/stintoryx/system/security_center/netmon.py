"""Network activity per application, live (SECURITY-SHIELD-01 · Network Intelligence). Read-only, in process.

What Windows gives without administrator rights, measured on the owner's PC (520 sockets read in 2 ms):
* every TCP/UDP socket with its process: connections per app, where to (this PC / home LAN / Internet), what it
  listens on and whether on every interface;
* bytes per NETWORK ADAPTER (net_io_counters), so the PC's real throughput.
NOT available without admin: bytes per application (Windows' per-process I/O counters mix disk and network; the
real per-app figure needs ETW, i.e. elevation). It is never estimated. No reverse DNS lookup either (it would send
every remote IP to the ISP and cost time): remote IPs are classified, ports named when well known.
Runs only while the owner looks at it (the page's timer stops when hidden); nothing is stored.
"""
from __future__ import annotations

import ipaddress
import time
from collections import Counter, defaultdict

PORTS = {20: 'FTP', 21: 'FTP', 22: 'SSH', 25: 'SMTP', 53: 'DNS', 80: 'HTTP', 123: 'NTP', 135: 'RPC', 139: 'NetBIOS',
         143: 'IMAP', 443: 'HTTPS', 445: 'SMB', 465: 'SMTPS', 587: 'SMTP', 853: 'DNS-over-TLS', 993: 'IMAPS',
         1883: 'MQTT', 3389: 'Escritorio remoto', 3478: 'STUN/TURN', 5040: 'CDP (Windows)', 5228: 'Google push',
         5222: 'XMPP', 5353: 'mDNS', 6881: 'P2P (BitTorrent)', 7680: 'Optimización de distribución',
         8080: 'HTTP alt', 8443: 'HTTPS alt', 27036: 'Steam (LAN)', 27015: 'Steam/juego', 27017: 'Steam/juego'}


def scope(ip):
    """'local' (this PC) | 'lan' | 'internet' | 'other'."""
    try:
        a = ipaddress.ip_address(ip.split('%')[0])
    except ValueError:
        return 'other'
    if a.is_loopback or a.is_unspecified:
        return 'local'
    if getattr(a, 'ipv4_mapped', None):
        a = a.ipv4_mapped
    if a.is_private or a.is_link_local:
        return 'lan'
    if a.is_multicast or a.is_reserved:
        return 'other'
    return 'internet'


def port_name(port):
    return PORTS.get(port)


def snapshot(prev=None, conns=None, io=None, now=None):
    """{'at', 'apps': [...], 'totals', 'adapters': {name: {'rx_bps','tx_bps'}}, 'new_internet_apps'}.
    Each app: {'name', 'pids', 'est': {scope: n}, 'remotes': [(ip, port, scope, service, n)], 'listen': [...],
    'udp': n}. `prev` (the previous snapshot) gives adapter rates and which apps newly reached the Internet."""
    import psutil
    now = now or time.monotonic()
    conns = psutil.net_connections('inet') if conns is None else conns
    names = {}

    def name(pid):
        if pid not in names:
            try:
                names[pid] = psutil.Process(pid).name() if pid else 'System'
            except psutil.Error:
                names[pid] = f'pid {pid}'
        return names[pid]
    apps = defaultdict(lambda: {'pids': set(), 'est': Counter(), 'remotes': Counter(), 'listen': set(), 'udp': 0})
    for c in conns:
        a = apps[name(c.pid)]
        a['pids'].add(c.pid)
        if c.type == 2:                                   # SOCK_DGRAM
            a['udp'] += 1
            continue
        if c.status == 'LISTEN' and c.laddr:
            where = 'all' if c.laddr.ip in ('0.0.0.0', '::') else scope(c.laddr.ip)
            a['listen'].add((c.laddr.port, where))
        elif c.status == 'ESTABLISHED' and c.raddr:
            s = scope(c.raddr.ip)
            a['est'][s] += 1
            if s in ('lan', 'internet'):
                a['remotes'][(c.raddr.ip, c.raddr.port, s)] += 1
    out = []
    for n, a in apps.items():
        out.append({'name': n, 'pids': sorted(a['pids']), 'est': dict(a['est']), 'udp': a['udp'],
                    'listen': sorted(a['listen']),
                    'remotes': [(ip, port, s, port_name(port), k) for (ip, port, s), k in a['remotes'].most_common(6)]})
    out.sort(key=lambda x: (-(x['est'].get('internet', 0) + x['est'].get('lan', 0)), x['name'].lower()))
    io = psutil.net_io_counters(pernic=True) if io is None else io
    adapters = {}
    if prev and prev.get('_io') and now > prev['at']:
        dt = now - prev['at']
        for k, v in io.items():
            p = prev['_io'].get(k)
            if p and v[0] >= p[0] and v[1] >= p[1]:      # a counter reset is skipped, never a negative rate
                rx, tx = (v[1] - p[1]) / dt, (v[0] - p[0]) / dt
                if rx or tx:
                    adapters[k] = {'rx_bps': rx, 'tx_bps': tx}
    inet_now = {x['name'] for x in out if x['est'].get('internet')}
    inet_before = set(prev.get('_inet') or ()) if prev else inet_now
    return {'at': now, 'apps': out, 'adapters': adapters,
            'totals': {'apps': len(out), 'internet': sum(x['est'].get('internet', 0) for x in out),
                       'lan': sum(x['est'].get('lan', 0) for x in out),
                       'listen_all': sum(1 for x in out for _p, w in x['listen'] if w == 'all')},
            'new_internet_apps': sorted(inet_now - inet_before),
            '_io': {k: (v.bytes_sent, v.bytes_recv) for k, v in io.items()}, '_inet': sorted(inet_now)}


def internet_apps(snap):
    """Names of the apps with a live Internet connection (a fingerprint for the daily scan's alerts)."""
    return sorted({x['name'] for x in snap['apps'] if x['est'].get('internet')})
