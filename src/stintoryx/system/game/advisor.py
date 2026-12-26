"""GAMING-01: recommendations from one session summary (+ that game's usual values and its profile). No Qt.

Each item: {'id', 'level' (info|notice|warn), 'kind' (MEASURED|HYPOTHESIS), 'data'}; texts live in the UI and
assistant layers. Thresholds are explicit constants. Nothing here changes the system: an item says what was
measured and what the owner could try, never applies it.

With PresentMon frame data (GAMING-02) the bottleneck, smoothness and pacing are MEASURED from frame times.
Without it a bottleneck is inferred from utilisation, so it is labelled HYPOTHESIS: a GPU near 100 % means the GPU sets the pace; a GPU well below that while the game's process uses
about one core's worth more than the rest means the game is likely limited by one thread (CPU-bound).
"""
from __future__ import annotations

GPU_BOUND = 95          # p95 GPU utilisation
GPU_IDLE = 80           # avg GPU utilisation under this, with the CPU signs, suggests CPU-bound
LIGHT = 30              # under this the GPU is barely used: a menu, a frame cap or V-Sync, never "CPU-bound"
VRAM_HIGH = 92          # p95 % of VRAM
RAM_HIGH = 88           # p95 % of RAM
GPU_HOT = 83            # max °C
THROTTLE_SHARE = 0.2    # share of samples with a throttle reason
BACKGROUND_HIGH = 8     # avg % of the whole CPU used by other processes
RTT_HIGH, RTT_JITTER, LOSS_HIGH = 80, 25, 0.05
DRIFT = 0.15            # 15 % worse than this game's usual
# GAMING-02 (frame data from PresentMon): these are MEASURED
FRAME_GPU_BOUND = 70    # % of frames where the GPU was busy >= 90 % of the frame
FRAME_CAPPED = 50       # % of frames where the CPU waited >= 25 % of the frame (frame cap / V-Sync)
FRAME_CPU_BOUND = 30    # GPU-bound share under this and little waiting: the CPU side sets the pace
STUTTER_HIGH = 6        # stutters per minute
LOW_RATIO = 0.6         # 1 % low under 60 % of the average: uneven frame pacing
DROPPED_HIGH = 5        # % of presented frames never displayed
COVERAGE_LOW = 50       # % of the session with frame data
HIGH_PERFORMANCE_PLANS = ('8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c', 'e9a42b02-d5df-448d-aa00-03f14749eb61')


def _s(summary, m, k='avg'):
    st = (summary.get('stats') or {}).get(m)
    return None if not st else st.get(k)


def stutters_comparable(fr, hz=None):
    """Stutter counts mean what the player sees with the GAMING-04 definition (one refresh repeated); sessions
    recorded before it are only comparable when the game did not run faster than the screen."""
    if not fr or fr.get('stutter_per_min') is None:
        return False
    return fr.get('stutter_def') == 2 or not hz or (fr.get('fps_avg') or 0) <= 1.05 * hz


def advise(summary, usual=None, profile=None):
    out = []
    add = lambda i, lvl, kind, **d: out.append({'id': i, 'level': lvl, 'kind': kind, 'data': d})   # noqa: E731
    from stintoryx.system.game.performance import invalid_reason
    why = invalid_reason(summary)
    if why:                                       # measured the wrong process: nothing here describes the game
        return [{'id': 'invalid_session', 'level': 'warn', 'kind': 'MEASURED', 'data': {'reason': why}}]
    gpu95, gpu_avg = _s(summary, 'gpu', 'p95'), _s(summary, 'gpu')
    cores, ncpu = _s(summary, 'game_cores'), (summary.get('env') or {}).get('cores') or 0
    cpu = _s(summary, 'cpu')
    fr = summary.get('frames') or {}
    measured = fr.get('status') == 'ok' and fr.get('frames')
    if measured:
        _frames(fr, add, usual, profile, (summary.get('env') or {}).get('monitor') or {})
    elif gpu95 is not None and gpu95 >= GPU_BOUND:
        add('gpu_bound', 'info', 'HYPOTHESIS', gpu_p95=gpu95)
    elif gpu_avg is not None and gpu_avg < LIGHT:
        add('light_load', 'info', 'HYPOTHESIS', gpu_avg=gpu_avg)      # menu, frame cap or V-Sync: not a bottleneck
    elif gpu_avg is not None and gpu_avg < GPU_IDLE and cores is not None and ncpu:
        # the game's process near one core more than the whole CPU average suggests a main thread at its limit
        if cores >= 0.8 and cpu is not None and cpu < 60:
            add('cpu_bound', 'notice', 'HYPOTHESIS', gpu_avg=gpu_avg, cores=round(cores, 1), cpu=cpu)
        else:
            add('gpu_headroom', 'info', 'HYPOTHESIS', gpu_avg=gpu_avg)
    th = summary.get('throttle') or {}
    if th.get('samples'):
        for why in ('thermal', 'power_cap', 'hw_slowdown'):
            share = th.get(why, 0) / th['samples']
            if share >= THROTTLE_SHARE:
                add(f'throttle_{why}', 'warn' if why != 'power_cap' else 'notice', 'MEASURED',
                    share=round(100 * share), temp_max=_s(summary, 'gpu_temp', 'max'))
    t = _s(summary, 'gpu_temp', 'max')
    if t is not None and t >= GPU_HOT:
        add('gpu_hot', 'warn', 'MEASURED', temp_max=t)
    v = _s(summary, 'vram_pct', 'p95')
    if v is not None and v >= VRAM_HIGH:
        add('vram_full', 'warn', 'MEASURED', vram_p95=v)
    r = _s(summary, 'ram', 'p95')
    if r is not None and r >= RAM_HIGH:
        add('ram_full', 'warn', 'MEASURED', ram_p95=r)
    bg = _s(summary, 'background_cpu')
    if bg is not None and bg >= BACKGROUND_HIGH:
        add('background', 'notice', 'MEASURED', avg=bg, top=summary.get('background_top') or [])
    ping, rtt = summary.get('ping') or {}, (summary.get('stats') or {}).get('rtt_ms')
    if ping.get('sent'):
        loss = ping.get('lost', 0) / ping['sent']
        if rtt and (rtt['avg'] >= RTT_HIGH or (rtt['p95'] or 0) - (rtt['p5'] or 0) >= RTT_JITTER):
            add('latency', 'notice', 'MEASURED', avg=rtt['avg'], jitter=round((rtt['p95'] or 0) - (rtt['p5'] or 0), 1))
        if loss >= LOSS_HIGH and ping['sent'] >= 5:
            add('icmp_loss', 'info', 'MEASURED', loss=round(100 * loss))      # many servers simply ignore ICMP
    env = summary.get('env') or {}
    mon = env.get('monitor') or {}
    if mon.get('hz') and mon.get('all') and max(mon['all']) > mon['hz']:
        add('monitor_slower', 'notice', 'MEASURED', hz=mon['hz'], best=max(mon['all']), res=mon.get('res'))
    target = (profile or {}).get('target_fps')
    if target and mon.get('hz') and target > mon['hz']:
        add('target_above_refresh', 'info', 'MEASURED', target=target, hz=mon['hz'])
    plan = env.get('power_plan') or {}
    perf_name = any(w in (plan.get('name') or '').lower() for w in ('high performance', 'alto rendimiento', 'ultimate',
                                                                 'máximo rendimiento', 'turbo', 'performance'))
    if plan and plan.get('guid') not in HIGH_PERFORMANCE_PLANS and not perf_name:   # vendors ship their own plans
        add('power_plan', 'info', 'MEASURED', name=plan.get('name'))
    if env.get('game_dvr') or env.get('capture'):
        add('game_dvr', 'info', 'MEASURED')
    if env.get('game_mode') is False:
        add('game_mode_off', 'info', 'MEASURED')
    for m, worse_up in (('gpu_temp', True), ('rtt_ms', True), ('background_cpu', True)):
        now, base = _s(summary, m), (usual or {}).get(m)
        if now is not None and base and worse_up and now > base * (1 + DRIFT) and now - base >= 2:
            add(f'drift_{m}', 'notice', 'MEASURED', now=now, usual=base)
    if not measured:
        add('no_fps', 'info', 'MEASURED', status=fr.get('status') or 'off')   # said with the reason, never estimated
    order = {'warn': 0, 'notice': 1, 'info': 2}
    return sorted(out, key=lambda x: order[x['level']])


def _frames(fr, add, usual, profile, mon):
    """Bottleneck and smoothness from real frame times (PresentMon). Replaces the utilisation hypothesis."""
    gb, cw = fr.get('gpu_bound_pct'), fr.get('cpu_wait_pct')
    if cw is not None and cw >= FRAME_CAPPED:
        add('frame_capped', 'info', 'MEASURED', cpu_wait=cw, fps=fr['fps_avg'])
    elif (fr.get('vsync_pct') or 0) >= 50 and (gb is None or gb < FRAME_GPU_BOUND):
        # measured: with V-Sync the wait is inside Present, not in CPU wait, so it must never read as "CPU-bound"
        add('vsync_capped', 'info', 'MEASURED', fps=fr['fps_avg'], hz=mon.get('hz'))
    elif gb is not None and gb >= FRAME_GPU_BOUND:
        add('frames_gpu_bound', 'info', 'MEASURED', gpu_bound=gb, fps=fr['fps_avg'])
    elif gb is not None and gb < FRAME_CPU_BOUND:
        add('frames_cpu_bound', 'notice', 'MEASURED', gpu_bound=gb, fps=fr['fps_avg'])
    spm, hz = fr.get('stutter_per_min'), mon.get('hz')
    if stutters_comparable(fr, hz) and spm >= STUTTER_HIGH:
        add('stutters', 'warn', 'MEASURED', per_min=spm, stutters=fr.get('stutters'))
    # above the refresh rate the screen still gets a new frame every refresh when the 1 % low stays near the Hz
    starved = not hz or fr.get('fps_1low', 0) < 0.95 * hz
    if fr.get('fps_1low') and fr['fps_1low'] < LOW_RATIO * fr['fps_avg'] and starved:
        add('uneven_pacing', 'notice', 'MEASURED', low=fr['fps_1low'], avg=fr['fps_avg'])
    # above the refresh rate a share of frames can never be shown: only the excess over that is a problem
    expected = max(0.0, 100 * (1 - hz / fr['fps_avg'])) if hz and fr.get('fps_avg') else 0.0
    if (fr.get('dropped_pct') or 0) - expected >= DROPPED_HIGH:
        add('dropped', 'notice', 'MEASURED', pct=fr['dropped_pct'])
    if 'composed' in (fr.get('present_mode') or '').lower() and 'independent' not in fr['present_mode'].lower():
        add('composed_present', 'notice', 'MEASURED', mode=fr['present_mode'])
    target = (profile or {}).get('target_fps')
    if target and fr['fps_avg'] < 0.95 * target:
        add('below_target', 'notice', 'MEASURED', fps=fr['fps_avg'], target=target)
    if mon.get('hz') and fr['fps_avg'] > 1.05 * mon['hz'] and not fr.get('vsync_pct'):
        add('above_refresh', 'info', 'MEASURED', fps=fr['fps_avg'], hz=mon['hz'])
    if (fr.get('coverage_pct') or 0) < COVERAGE_LOW:
        add('frames_partial', 'info', 'MEASURED', coverage=fr.get('coverage_pct'))
    for m, worse_up in (('fps_avg', False), ('fps_1low', False), ('stutter_per_min', True)):
        now, base = fr.get(m), (usual or {}).get(m)
        if m == 'stutter_per_min' and not stutters_comparable(fr, hz):
            continue
        if now is None or not base:
            continue
        worse = now > base * (1 + DRIFT) and now - base >= 1 if worse_up else now < base * (1 - DRIFT)
        if worse:
            add(f'drift_{m}', 'notice', 'MEASURED', now=now, usual=base)
