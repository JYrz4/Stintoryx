"""Private child entry point. Fixed allowlist; no arbitrary callable dispatch."""
from contextlib import redirect_stdout
import pickle
import sys


def execute(operation, payload):
    if operation == "http":
        import urllib.request
        import urllib.error
        url, data, headers, method, timeout = payload
        from urllib.parse import urlsplit
        allowed = {("GET", "/api/ping"), ("GET", "/api/tags"),
                   ("POST", "/api/chat"), ("POST", "/v1/chat/completions")}
        if not any(method == verb and urlsplit(url).path.endswith(path) for verb, path in allowed):
            raise ValueError("Unsupported query endpoint")
        # Stintoryx makes no Internet connections: only a model server on this computer (Ollama) is reachable.
        import ipaddress
        host = urlsplit(url).hostname or ""
        try:
            loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError("Only local servers are allowed")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read(), list(response.headers.items()), response.status
        except urllib.error.HTTPError as exc:
            with exc:
                # Error bodies/headers may echo prompts, credentials or URLs.
                # Preserve only the existing vision classification and status.
                import json
                vision_unavailable = False
                if exc.code in (400, 422):
                    try:
                        body = json.loads(exc.read().decode("utf-8", errors="replace"))
                        detail = str(body.get("detail") or body.get("error") or "").lower()
                        vision_unavailable = "vision" in detail or "image" in detail
                    except Exception:
                        pass
                public_body = b'{"detail":"vision unavailable"}' if vision_unavailable else b'{}'
                return public_body, [], exc.code
    if operation == "race_list":           # CHAT-CORE-02: the list Historial › Análisis de carrera reads
        from stintoryx.sessions.race_analysis import races
        return races(payload.get("results_dir"), payload.get("log_folder"))
    if operation == "strategy_evidence":   # CHAT-CORE-02: what `python -m stintoryx.strategy.strategy_v3` returns for its races
        from stintoryx.strategy import strategy_v3 as sv
        found, errors, incomplete = sv._read(list(payload.get("races") or []))
        return {"items": sv.evidence_from_results(found, incomplete), "errors": errors, "incomplete": incomplete}
    if operation == "coach_session":       # APP-INTEGRATION-02: the Coach's own reading of one recording
        from stintoryx.driving import performance_coach as pc
        from stintoryx.telemetry.race_stint import read_stint
        session = payload.get("session") or {}
        laps, excluded = pc.detail_laps(read_stint(session.get("path")), session)
        zones = pc.zones(laps)
        opps = pc.opportunities(laps, zones)
        goals = {}
        for g in payload.get("goals") or ():
            try:                           # zone_time (COACH-02 segment) goals are evaluated by the Lab, not here
                goals[g["id"]] = None if g.get("metric") == "zone_time" else pc.metric_value(g, laps, zones)
            except (KeyError, TypeError, ValueError):
                goals[g["id"]] = None
        return {"laps": len(laps), "excluded": excluded, "zones": len(zones), "opps": opps,
                "drills": [{k: v for k, v in d.items() if k != "from"} for d in pc.drills(opps, payload.get("profile"))], "goals": goals}
    raise ValueError("Unsupported read operation")


def main():
    try:
        operation, payload = pickle.load(sys.stdin.buffer)
        # SDK diagnostics must never corrupt the protocol or reach application logs.
        with redirect_stdout(sys.stderr):
            reply = (True, execute(operation, payload))
    except Exception as exc:
        reply = (False, type(exc).__name__)
    pickle.dump(reply, sys.stdout.buffer)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
