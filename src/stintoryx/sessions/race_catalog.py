"""DATA-02I: Catalog of real LMU DuckDB sessions, verified laps, and comparison eligibility.

Provides read-only inspection of genuine Le Mans Ultimate telemetry recordings in `_real_samples`
and explicitly chosen user files / directories.
Enforces strict verification rules:
- No segment is promoted to 'complete lap' by approximate distance or duration.
- Requires verified start/finish line crossings and temporal continuity.
- Evaluates comparison eligibility: strictly requires at least two complete verified laps
  on compatible circuits and track layouts with accredited time references.
- Filters out all driver personal identifiers (DriverName, SteamID, accounts).
- Reuses stintoryx.setups.race_engineer.read_setup to inspect saved .svm setup files and labels any link
  as manual user association, never verified track setup.
- Handles missing, corrupt, or incompatible DuckDB files without crashing.
"""
from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from stintoryx.telemetry.race_duckdb import MAX_BYTES, _digest, _safe_meta_value, read_preview
from stintoryx.i18n import tr


@dataclass
class RealLapInfo:
    """Information about a verified lap or partial segment within a real DuckDB recording."""
    lap_number: int
    complete_lap_verified: bool
    duration_s: float
    distance_m: float
    start_m: float
    end_m: float
    gps_start_s: Optional[float] = None
    gps_end_s: Optional[float] = None
    verification_status: str = 'not_eligible'  # D1 tiers: VERIFICATION_TIERS
    verification_note: str = ''
    extra_warnings: Tuple[str, ...] = ()
    lap_uid: str = ''            # '<file sha256>:<segment id>', deterministic
    recorded_lap_time_s: Optional[float] = None   # official LMU Lap Time (verified laps only)
    time_source: str = 'gps_time'                 # 'lmu_lap_time' | 'gps_time'
    # STRATEGY-RELIABILITY-02: level drop over the verified lap (Fuel Level L / Virtual Energy %),
    # None with the reason in *_status ('ok' when the value is credited).
    fuel_used_l: Optional[float] = None
    fuel_status: str = 'not_available'
    energy_used_pct: Optional[float] = None
    energy_status: str = 'not_available'

    @property
    def comparable(self) -> bool:
        """Only a complete VERIFIED lap may be compared as valid."""
        return self.complete_lap_verified and self.verification_status == 'verified'

    def to_dict(self) -> dict:
        return {
            'lap_number': self.lap_number,
            'complete_lap_verified': self.complete_lap_verified,
            'duration_s': self.duration_s,
            'distance_m': self.distance_m,
            'start_m': self.start_m,
            'end_m': self.end_m,
            'gps_start_s': self.gps_start_s,
            'gps_end_s': self.gps_end_s,
            'verification_status': self.verification_status,
            'verification_note': self.verification_note,
            'extra_warnings': list(self.extra_warnings),
            'lap_uid': self.lap_uid,
            'recorded_lap_time_s': self.recorded_lap_time_s,
            'time_source': self.time_source,
            'fuel_used_l': self.fuel_used_l,
            'fuel_status': self.fuel_status,
            'energy_used_pct': self.energy_used_pct,
            'energy_status': self.energy_status,
        }


VERIFICATION_TIERS = ('verified', 'plausible', 'ambiguous', 'not_eligible')


def _resource_fields(lap: dict, is_complete: bool) -> dict:
    """Fuel/energy use of a verified lap from the reader; anything unproven stays None."""
    out = {}
    for key, value_key in (('fuel', 'fuel_used_l'), ('energy', 'energy_used_pct')):
        value, status = lap.get(value_key), lap.get(key + '_status')
        ok = (is_complete and status == 'ok' and not isinstance(value, bool)
              and isinstance(value, (int, float)) and math.isfinite(value) and value > 0)
        out[value_key] = float(value) if ok else None
        out[key + '_status'] = 'ok' if ok else (status if isinstance(status, str) and status != 'ok'
                                               else 'not_available')
    return out


def tier_label(status: str) -> str:
    """Localized label of a D1 verification tier (literal keys; unknown -> not eligible)."""
    labels = {
        'verified': tr('race_catalog.d1_verified'),
        'plausible': tr('race_catalog.d1_plausible'),
        'ambiguous': tr('race_catalog.d1_ambiguous'),
    }
    return labels.get(status, tr('race_catalog.d1_not_eligible'))


@dataclass
class RealSessionInfo:
    """Sanitized metadata and verified laps of an authentic LMU recording."""
    session_id: str
    file_path: str
    file_name: str
    file_size_bytes: int
    file_sha256: str
    circuit_id: str
    track_layout: str
    car_name: str
    car_class: str
    session_type: str
    session_date: str
    gps_duration_s: float
    complete_lap_count: int
    partial_segment_count: int
    laps: List[RealLapInfo] = field(default_factory=list)
    data_status: str = 'VERIFIED_READY'  # 'VERIFIED_READY' | 'DATA_ERROR' | 'INCOMPATIBLE'
    status_reason: str = ''
    raw_metadata: Dict[str, str] = field(default_factory=dict)
    # RACE-ENGINEER-03: the setup LMU recorded at the start (stintoryx.setups.race_setup_memory.read_car_setup).
    car_setup: Dict = field(default_factory=dict)
    # OFFLINE-TRAMOS-01: why D1 gave no analysis ('' when it did), e.g. 'clock_or_units_unverified:time_nonmonotonic'
    analysis_reason: str = ''

    @property
    def recording_class(self) -> str:
        """'complete' laps | 'partial' synchronized segments only | 'unsynchronized' readable channels whose clock or
        units D1 cannot verify | 'insufficient' nothing usable | 'unreadable'. No lap count makes a file 'defective'."""
        if self.data_status != 'VERIFIED_READY':
            return 'unreadable'
        if self.complete_lap_count:
            return 'complete'
        if self.partial_segment_count:
            return 'partial'
        return 'unsynchronized' if self.analysis_reason.startswith('clock_or_units_unverified') else 'insufficient'

    def to_dict(self) -> dict:
        return {
            'session_id': self.session_id,
            'file_path': self.file_path,
            'file_name': self.file_name,
            'file_size_bytes': self.file_size_bytes,
            'file_sha256': self.file_sha256,
            'circuit_id': self.circuit_id,
            'track_layout': self.track_layout,
            'car_name': self.car_name,
            'car_class': self.car_class,
            'session_type': self.session_type,
            'session_date': self.session_date,
            'gps_duration_s': self.gps_duration_s,
            'complete_lap_count': self.complete_lap_count,
            'partial_segment_count': self.partial_segment_count,
            'laps': [l.to_dict() for l in self.laps],
            'data_status': self.data_status,
            'status_reason': self.status_reason,
            'raw_metadata': dict(self.raw_metadata),
            'car_setup': dict(self.car_setup),
            'analysis_reason': self.analysis_reason,
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'RealSessionInfo':
        """Inverse of to_dict for sessions returned by the read-only reader process."""
        values = dict(data)
        values['laps'] = [RealLapInfo(**dict(lap, extra_warnings=tuple(lap.get('extra_warnings', ()))))
                          for lap in data.get('laps', [])]
        values['raw_metadata'] = dict(data.get('raw_metadata', {}))
        values['car_setup'] = dict(data.get('car_setup') or {})
        return cls(**values)


@dataclass
class SvmAssociation:
    """Explicit association metadata between a selected DuckDB session and an SVM setup file.

    DATA-02J: Precision of .svm associations:
    - Never treat different text strings as proof of physical incompatibility.
    - Accurately differentiates:
      * 'LITERAL_MATCH': Declared car/track literally match.
      * 'UNVERIFIED_EQUIVALENCE': Different names with unverified equivalence (no proof of conflict nor equivalence).
      * 'VERIFIED_CONFLICT': Verified conflict by incompatible identifiers (e.g. contradictory car classes or incompatible tracks).
      * 'NOT_AVAILABLE': Information missing.
    - Always strictly tags verified_in_session=False and association_type='manual'.
    """
    svm_path: str
    svm_name: str
    svm_file_sha256: str
    svm_car: str
    svm_track: str
    svm_upgrade: str
    param_count: int
    association_type: str = 'manual'  # strictly 'manual', never 'certified'
    verified_in_session: bool = False  # strictly False: configuration used on track is NOT verified
    relation_status: str = 'NOT_AVAILABLE'  # 'LITERAL_MATCH', 'UNVERIFIED_EQUIVALENCE', 'VERIFIED_CONFLICT', 'NOT_AVAILABLE'
    is_conflict: bool = False
    conflict_reason: str = ''
    status_message: str = ''
    duckdb_session_id: Optional[str] = None
    duckdb_car: Optional[str] = None
    duckdb_track: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            'svm_path': self.svm_path,
            'svm_name': self.svm_name,
            'svm_file_sha256': self.svm_file_sha256,
            'svm_car': self.svm_car,
            'svm_track': self.svm_track,
            'svm_upgrade': self.svm_upgrade,
            'param_count': self.param_count,
            'association_type': self.association_type,
            'verified_in_session': self.verified_in_session,
            'relation_status': self.relation_status,
            'is_conflict': self.is_conflict,
            'conflict_reason': self.conflict_reason,
            'status_message': self.status_message,
            'duckdb_session_id': self.duckdb_session_id,
            'duckdb_car': self.duckdb_car,
            'duckdb_track': self.duckdb_track,
        }


@dataclass
class ComparisonEligibility:
    """Eligibility assessment for comparing two real sessions or laps."""
    eligible: bool
    reason_code: str
    message: str
    lap_a_number: Optional[int] = None
    lap_b_number: Optional[int] = None
    circuit: Optional[str] = None
    track_layout: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            'eligible': self.eligible,
            'reason_code': self.reason_code,
            'message': self.message,
            'lap_a_number': self.lap_a_number,
            'lap_b_number': self.lap_b_number,
            'circuit': self.circuit,
            'track_layout': self.track_layout,
        }


_CATALOG_META_KEYS = frozenset({'TrackName', 'TrackLayout', 'CarName', 'CarClass',
                                 'SessionType', 'RecordingTime', 'SessionTime', 'WeatherConditions',
                                 'GameVersion', 'Game_Version', 'LMUVersion', 'LMU_Version', 'BuildVersion'})


def _get_real_samples_dir() -> Path:
    """Optional read-only recordings supplied next to a checkout."""
    from stintoryx.core.paths import APP_DIR
    return APP_DIR / "_real_samples"


def _read_session_gps_duration(conn) -> float:
    """Read total duration from GPS Time channel without loading all rows into RAM."""
    try:
        r = conn.execute('SELECT min(value), max(value), count(*) FROM "GPS Time"').fetchone()
        if r and r[0] is not None and r[1] is not None and r[2] and r[2] >= 2:
            return float(max(0.0, r[1] - r[0]))
    except Exception:
        pass
    return 0.0


def inspect_real_session(file_path: Path) -> RealSessionInfo:
    """Inspect a single real DuckDB recording in read-only mode, extracting verified metrics.

    Handles missing, corrupt, or incompatible DuckDB files cleanly, returning explicit status.
    """
    path = Path(file_path)
    session_id = hashlib.sha256(path.name.encode('utf-8')).hexdigest()[:16]
    not_avail = tr('race_catalog.not_available')

    # 1. Existence and size validation
    if not path.is_file() or path.suffix.lower() != '.duckdb':
        return RealSessionInfo(
            session_id=session_id,
            file_path=str(path),
            file_name=path.name,
            file_size_bytes=path.stat().st_size if path.is_file() else 0,
            file_sha256='',
            circuit_id=not_avail,
            track_layout=not_avail,
            car_name=not_avail,
            car_class=not_avail,
            session_type=not_avail,
            session_date=not_avail,
            gps_duration_s=0.0,
            complete_lap_count=0,
            partial_segment_count=0,
            laps=[],
            data_status='DATA_ERROR',
            status_reason=tr('race_catalog.status_corrupt'),
            raw_metadata={},
        )

    file_size = path.stat().st_size
    if file_size == 0 or file_size > MAX_BYTES:
        return RealSessionInfo(
            session_id=session_id,
            file_path=str(path),
            file_name=path.name,
            file_size_bytes=file_size,
            file_sha256='',
            circuit_id=not_avail,
            track_layout=not_avail,
            car_name=not_avail,
            car_class=not_avail,
            session_type=not_avail,
            session_date=not_avail,
            gps_duration_s=0.0,
            complete_lap_count=0,
            partial_segment_count=0,
            laps=[],
            data_status='DATA_ERROR',
            status_reason=tr('race_catalog.status_corrupt'),
            raw_metadata={},
        )

    import duckdb

    try:
        sha_before = _digest(path).hex()
    except Exception:
        return RealSessionInfo(
            session_id=session_id,
            file_path=str(path),
            file_name=path.name,
            file_size_bytes=file_size,
            file_sha256='',
            circuit_id=not_avail,
            track_layout=not_avail,
            car_name=not_avail,
            car_class=not_avail,
            session_type=not_avail,
            session_date=not_avail,
            gps_duration_s=0.0,
            complete_lap_count=0,
            partial_segment_count=0,
            laps=[],
            data_status='DATA_ERROR',
            status_reason=tr('race_catalog.status_corrupt'),
            raw_metadata={},
        )

    session_id = sha_before  # content identity: renamed copies are the same recording

    try:
        conn = duckdb.connect(str(path), read_only=True, config={
            'enable_external_access': 'false',
            'autoload_known_extensions': 'false',
            'autoinstall_known_extensions': 'false',
            'threads': '1',
            'memory_limit': '256MB',
            'temp_directory': '',          # never spill next to the original recording
        })
    except Exception:
        return RealSessionInfo(
            session_id=session_id,
            file_path=str(path),
            file_name=path.name,
            file_size_bytes=file_size,
            file_sha256=sha_before,
            circuit_id=not_avail,
            track_layout=not_avail,
            car_name=not_avail,
            car_class=not_avail,
            session_type=not_avail,
            session_date=not_avail,
            gps_duration_s=0.0,
            complete_lap_count=0,
            partial_segment_count=0,
            laps=[],
            data_status='DATA_ERROR',
            status_reason=tr('race_catalog.status_corrupt'),
            raw_metadata={},
        )

    try:
        # Check tables in database
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_type='BASE TABLE'"
        ).fetchall()}

        if not tables or ('metadata' not in tables and 'GPS Time' not in tables and 'Lap Dist' not in tables):
            conn.close()
            return RealSessionInfo(
                session_id=session_id,
                file_path=str(path),
                file_name=path.name,
                file_size_bytes=file_size,
                file_sha256=sha_before,
                circuit_id=not_avail,
                track_layout=not_avail,
                car_name=not_avail,
                car_class=not_avail,
                session_type=not_avail,
                session_date=not_avail,
                gps_duration_s=0.0,
                complete_lap_count=0,
                partial_segment_count=0,
                laps=[],
                data_status='INCOMPATIBLE',
                status_reason=tr('race_catalog.status_incompatible'),
                raw_metadata={},
            )

        raw_meta = {}
        car_setup = {}
        if 'metadata' in tables:
            meta_rows = conn.execute('SELECT * FROM metadata LIMIT 128').fetchall()
            for k, v in meta_rows:
                if isinstance(k, str) and isinstance(v, str):
                    k_clean = k.strip()
                    if k_clean == 'CarSetup':
                        from stintoryx.setups.race_setup_memory import read_car_setup
                        car_setup = read_car_setup(v, conn, tables)
                        continue
                    # HOST: allowlist of the keys the catalog uses (LAB used a PII denylist);
                    # values pass the reader's path/control-character filter.
                    if k_clean not in _CATALOG_META_KEYS:
                        continue
                    safe = _safe_meta_value(v)
                    if safe:
                        raw_meta[k_clean] = safe

        # Circuit & Layout
        circuit_id = raw_meta.get('TrackName') or not_avail
        # HOST: a layout is only what the recording declares; never inferred from the circuit name.
        track_layout = raw_meta.get('TrackLayout') or not_avail

        # Car & Class
        car_name = raw_meta.get('CarName') or not_avail
        car_class = raw_meta.get('CarClass') or not_avail

        # Session type and date
        session_type = raw_meta.get('SessionType') or not_avail
        session_date = raw_meta.get('RecordingTime') or raw_meta.get('SessionTime') or not_avail

        # GPS accredited duration
        gps_duration = _read_session_gps_duration(conn)
    except Exception:
        conn.close()
        return RealSessionInfo(
            session_id=session_id,
            file_path=str(path),
            file_name=path.name,
            file_size_bytes=file_size,
            file_sha256=sha_before,
            circuit_id=not_avail,
            track_layout=not_avail,
            car_name=not_avail,
            car_class=not_avail,
            session_type=not_avail,
            session_date=not_avail,
            gps_duration_s=0.0,
            complete_lap_count=0,
            partial_segment_count=0,
            laps=[],
            data_status='DATA_ERROR',
            status_reason=tr('race_catalog.status_corrupt'),
            raw_metadata={},
        )
    finally:
        try:
            conn.close()
        except Exception:
            pass

    # Extract verified laps using existing race_duckdb read_preview
    try:
        preview = read_preview(path, include_visual=False)
        sha_after = _digest(path).hex()
        if sha_before != sha_after:
            raise ValueError("DuckDB file was modified during read!")
    except Exception:
        return RealSessionInfo(
            session_id=session_id,
            file_path=str(path),
            file_name=path.name,
            file_size_bytes=file_size,
            file_sha256=sha_before,
            circuit_id=circuit_id,
            track_layout=track_layout,
            car_name=car_name,
            car_class=car_class,
            session_type=session_type,
            session_date=session_date,
            gps_duration_s=gps_duration,
            complete_lap_count=0,
            partial_segment_count=0,
            laps=[],
            data_status='INCOMPATIBLE',
            status_reason=tr('race_catalog.status_incompatible'),
            raw_metadata=raw_meta,
        )

    driving_ana = preview.get('driving_analysis', {})
    laps_data = driving_ana.get('laps', [])

    real_laps = []
    complete_count = 0
    partial_count = 0

    for idx, lap in enumerate(laps_data, 1):
        lap_no = lap.get('lap_number', idx)
        is_complete = bool(lap.get('complete_lap_verified', False))
        dur_s = float(lap.get('covered_duration_s', 0.0))
        dist_m = float(lap.get('distance_span_m', 0.0))
        gps_start = lap.get('gps_start_s')
        gps_end = lap.get('gps_end_s')
        extra_warn = tuple(lap.get('warning_codes', ()))

        # Determine start/end distances
        samples = lap.get('samples', ())
        if samples:
            start_m = samples[0][1]
            end_m = samples[-1][1]
        else:
            start_m = 0.0
            end_m = dist_m

        ver_status = lap.get('verification_status')
        if ver_status not in VERIFICATION_TIERS:
            ver_status = 'not_eligible'   # unknown evidence is never promoted
        is_complete = is_complete and ver_status == 'verified'
        if is_complete:
            complete_count += 1
            ver_note = tr('race_catalog.lap_complete_verified')
        else:
            partial_count += 1
            # Measured facts only: Lap Dist at start and distance covered; no assumed track length.
            reasons = []
            if start_m > 25.0:
                reasons.append(tr('race_catalog.reason_start_offset').format(start_m=f"{start_m:.0f}"))
            reasons.append(tr('race_catalog.reason_covered_distance').format(dist_m=f"{dist_m:.0f}"))
            if ver_status == 'not_eligible':
                reasons.append(tr('race_catalog.reason_missing_gate_crossings'))
            elif ver_status == 'plausible':
                reasons.append(tr('race_catalog.reason_no_lap_time'))
            ver_note = tier_label(ver_status) + ' · ' + ' · '.join(reasons)
        rec_time = lap.get('recorded_lap_time_s')
        local_uid = lap.get('lap_uid') or f"segment:{lap_no}:{idx}"

        real_laps.append(RealLapInfo(
            lap_number=lap_no,
            complete_lap_verified=is_complete,
            duration_s=dur_s,
            distance_m=dist_m,
            start_m=start_m,
            end_m=end_m,
            gps_start_s=float(gps_start) if isinstance(gps_start, (int, float)) else None,
            gps_end_s=float(gps_end) if isinstance(gps_end, (int, float)) else None,
            verification_status=ver_status,
            verification_note=ver_note,
            extra_warnings=extra_warn,
            lap_uid=sha_before + ':' + str(local_uid),
            recorded_lap_time_s=float(rec_time) if is_complete and isinstance(rec_time, (int, float)) else None,
            time_source='lmu_lap_time' if is_complete and isinstance(rec_time, (int, float)) else 'gps_time',
            **_resource_fields(lap, is_complete),
        ))

    return RealSessionInfo(
        session_id=session_id,
        file_path=str(path),
        file_name=path.name,
        file_size_bytes=file_size,
        file_sha256=sha_before,
        circuit_id=circuit_id,
        track_layout=track_layout,
        car_name=car_name,
        car_class=car_class,
        session_type=session_type,
        session_date=session_date,
        gps_duration_s=gps_duration,
        complete_lap_count=complete_count,
        partial_segment_count=partial_count,
        laps=real_laps,
        data_status='VERIFIED_READY',
        status_reason=tr('race_catalog.status_ready'),
        raw_metadata=raw_meta,
        car_setup=car_setup,
        analysis_reason='' if driving_ana.get('status') == 'ready' else ':'.join(
            x for x in (driving_ana.get('reason_code') or 'unavailable', driving_ana.get('detail_code')) if x),
    )


def collect_catalog_paths(
    directory: Optional[Path] = None,
    explicit_files: Optional[List[Path]] = None,
    default_dir: bool = True,
) -> List[Path]:
    """Explicit files first, then *.duckdb of one directory (no recursion, no disk search).

    default_dir=False: without an explicit directory only the explicit files are listed
    (the UI scans nothing the user did not choose).
    """
    file_paths: List[Path] = []
    seen = set()

    # 1. Add explicit files first
    if explicit_files:
        for f in explicit_files:
            try:
                p = Path(f).resolve()
                if p not in seen:
                    seen.add(p)
                    file_paths.append(p)
            except Exception:
                continue

    # 2. Add files from directory
    folder = Path(directory).resolve() if directory else (_get_real_samples_dir().resolve() if default_dir else None)
    if folder is not None and folder.is_dir():
        for p in sorted(folder.glob("*.duckdb")):
            try:
                resolved = p.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    file_paths.append(resolved)
            except Exception:
                continue
    return file_paths


def scan_real_sessions(
    directory: Optional[Path] = None,
    explicit_files: Optional[List[Path]] = None,
) -> List[RealSessionInfo]:
    """Scan directory and/or explicit list of files for real DuckDB recordings."""
    sessions = []
    for path in collect_catalog_paths(directory, explicit_files):
        sess = inspect_real_session(path)
        if sess is not None:
            sessions.append(sess)

    return sessions


def inspect_svm_file(svm_path: Path, session: Optional[RealSessionInfo] = None) -> Optional[SvmAssociation]:
    """Inspect an SVM file using stintoryx.setups.race_engineer.read_setup and evaluate association with a DuckDB session.

    DATA-02J:
    - Distinguish 4 states:
      * 'LITERAL_MATCH': Car and track names literally match.
      * 'UNVERIFIED_EQUIVALENCE': Different names with unverified equivalence.
      * 'VERIFIED_CONFLICT': Verified conflict by contradictory verifiable identifiers (classes/tracks).
      * 'NOT_AVAILABLE': Missing information.
    - Never treat different text strings as proof of physical incompatibility.
    - Always tag association_type='manual' and verified_in_session=False.
    """
    from stintoryx.setups.race_engineer import read_setup
    path = Path(svm_path)
    if not path.is_file() or path.suffix.lower() != '.svm':
        return None

    try:
        setup = read_setup(path)
    except Exception:
        return None

    not_avail = tr('race_catalog.not_available')
    svm_car = setup.car or not_avail
    svm_track = setup.track or not_avail
    svm_upgrade = setup.upgrade or not_avail

    duckdb_sess_id = None
    duckdb_car = None
    duckdb_track = None
    relation_status = 'NOT_AVAILABLE'
    is_conflict = False
    conflict_reason = ''
    status_message = tr('race_catalog.not_available')

    if session is not None and session.data_status == 'VERIFIED_READY':
        duckdb_sess_id = session.session_id
        duckdb_car = session.car_name
        duckdb_track = session.circuit_id

        has_car_info = (svm_car != not_avail and duckdb_car != not_avail)
        has_track_info = (svm_track != not_avail and duckdb_track != not_avail)

        if not has_car_info and not has_track_info:
            relation_status = 'NOT_AVAILABLE'
            status_message = tr('race_catalog.not_available')
        else:
            # 1. Check for verified conflict by known incompatible contracts (e.g. mutually exclusive classes or tracks)
            known_classes = {
                'hypercar': {'hypercar', 'hyper', 'lmh', 'lmdh', 'peugeot', 'cadillac', 'ferrari 499p', 'porsche 963', 'toyota gr010', 'alpine a424', 'bmw m hybrid'},
                'lmp2': {'lmp2', 'oreca 07'},
                'gte': {'gte', 'gte-am', 'gte-pro', '488 gte', 'porsche 911 rsr', 'vantage gte', 'corvette c8.r'},
                'gt3': {'gt3', 'lmgt3', 'synthetic_gt3', 'm4 gt3', '911 gt3', '296 gt3', 'huracan gt3', 'vantage gt3', 'corvette z06 gt3'},
            }

            def detect_class(text: str) -> Optional[str]:
                if not text or text == not_avail:
                    return None
                tl = text.casefold()
                for c_name, aliases in known_classes.items():
                    for a in aliases:
                        if a in tl:
                            return c_name
                return None

            duck_class = detect_class(session.car_class or "") or detect_class(duckdb_car or "")
            svm_class = detect_class(svm_car) or detect_class(svm_upgrade)

            known_tracks = {
                'le_mans': {'sarthe', 'le mans', 'lemans'},
                'sebring': {'sebring'},
                'portimao': {'portimao', 'algarve'},
                'spa': {'spa', 'francorchamps'},
                'monza': {'monza'},
                'fuji': {'fuji'},
                'bahrain': {'bahrain', 'sakhir'},
                'imola': {'imola'},
                'cota': {'cota', 'austin', 'americas'},
                'interlagos': {'interlagos', 'sao paulo'},
                'losail': {'losail', 'lusail', 'qatar'},
            }

            def detect_track(text: str) -> Optional[str]:
                if not text or text == not_avail:
                    return None
                tl = text.casefold()
                for t_name, aliases in known_tracks.items():
                    for a in aliases:
                        if a in tl:
                            return t_name
                return None

            duck_track_group = detect_track(duckdb_track or "")
            svm_track_group = detect_track(svm_track or "")

            conflict_parts = []
            if duck_class and svm_class and duck_class != svm_class:
                conflict_parts.append(
                    f"Coche DuckDB ({duckdb_car}) vs Coche SVM ({svm_car}) [Clases incompatibles: {duck_class.upper()} vs {svm_class.upper()}]"
                )
            if duck_track_group and svm_track_group and duck_track_group != svm_track_group:
                conflict_parts.append(
                    f"Circuito DuckDB ({duckdb_track}) vs Circuito SVM ({svm_track})"
                )

            if conflict_parts:
                relation_status = 'VERIFIED_CONFLICT'
                is_conflict = True
                conflict_reason = ' · '.join(conflict_parts)
                status_message = tr('race_catalog.svm_verified_conflict').format(details=conflict_reason)
            else:
                # 2. Check for literal match
                car_literal = (
                    has_car_info and
                    svm_car.strip().casefold() == duckdb_car.strip().casefold()
                )
                track_literal = (
                    not has_track_info or
                    svm_track.strip().casefold() == duckdb_track.strip().casefold()
                )

                if car_literal and track_literal:
                    relation_status = 'LITERAL_MATCH'
                    is_conflict = False
                    status_message = tr('race_catalog.svm_match_literal')
                else:
                    # 3. Different strings with unverified equivalence
                    relation_status = 'UNVERIFIED_EQUIVALENCE'
                    is_conflict = False
                    status_message = tr('race_catalog.svm_unverified_equivalence').format(
                        duck=duckdb_car or not_avail,
                        svm=svm_car or not_avail,
                    )

    return SvmAssociation(
        svm_path=str(path),
        svm_name=path.name,
        svm_file_sha256=setup.digest,
        svm_car=svm_car,
        svm_track=svm_track,
        svm_upgrade=svm_upgrade,
        param_count=len(setup.parameters),
        association_type='manual',
        verified_in_session=False,
        relation_status=relation_status,
        is_conflict=is_conflict,
        conflict_reason=conflict_reason,
        status_message=status_message,
        duckdb_session_id=duckdb_sess_id,
        duckdb_car=duckdb_car,
        duckdb_track=duckdb_track,
    )


def find_lap(session: Optional[RealSessionInfo], lap_uid: Optional[str]) -> Optional[RealLapInfo]:
    """The lap with this exact lap_uid; None when absent or (defensively) not unique."""
    if session is None or not lap_uid:
        return None
    matches = [lap for lap in session.laps if lap.lap_uid == lap_uid]
    return matches[0] if len(matches) == 1 else None


def evaluate_comparison_eligibility(
    session_a: Optional[RealSessionInfo],
    lap_a_uid: Optional[str],
    session_b: Optional[RealSessionInfo],
    lap_b_uid: Optional[str],
    catalog_sessions: Optional[List[RealSessionInfo]] = None,
) -> ComparisonEligibility:
    """Evaluate whether two real laps qualify for genuine offline telemetry comparison.

    D1: laps are identified by lap_uid (file SHA-256 + measured segment), never by lap
    number, so two laps with the same number in different files or segments cannot be
    confused. Only complete VERIFIED laps with declared identical identity qualify.
    """
    if session_a is None or session_b is None or not lap_a_uid or not lap_b_uid:
        total_complete = 0
        total_partial = 0
        valid_files = 0
        if catalog_sessions:
            for s in catalog_sessions:
                if s.data_status == 'VERIFIED_READY':
                    valid_files += 1
                    total_complete += s.complete_lap_count
                    total_partial += s.partial_segment_count
        msg = tr('race_catalog.compare_disabled_general').format(
            files=valid_files, complete=total_complete, partial=total_partial
        )
        return ComparisonEligibility(eligible=False, reason_code='insufficient_complete_laps', message=msg)

    lap_a, lap_b = find_lap(session_a, lap_a_uid), find_lap(session_b, lap_b_uid)
    number_a = lap_a.lap_number if lap_a else None
    number_b = lap_b.lap_number if lap_b else None

    def verdict(code, message, **extra):
        return ComparisonEligibility(False, code, message, number_a, number_b, **extra)

    for side, session in (('a', session_a), ('b', session_b)):
        if session.data_status != 'VERIFIED_READY':
            return verdict(f'session_{side}_error', f"{session.file_name}: {session.status_reason}")
    if lap_a_uid == lap_b_uid:
        return verdict('same_lap', tr('race_compare.same_lap'))
    for side, lap, uid, session in (('a', lap_a, lap_a_uid, session_a), ('b', lap_b, lap_b_uid, session_b)):
        if lap is None:
            if any(x.lap_uid == uid for x in session.laps):
                return verdict('lap_ambiguous', tr('race_compare.error_lap_ambiguous'))
            return verdict(f'lap_{side}_missing', tr('race_catalog.compare_lap_missing').format(
                lap=str(uid).rsplit(":", 1)[-1], sess=session.file_name))
    for side, lap, session in (('a', lap_a, session_a), ('b', lap_b, session_b)):
        if not lap.comparable:
            return verdict(f'lap_{side}_partial', tr('race_catalog.compare_lap_not_complete').format(
                lap=lap.lap_number, sess=session.file_name, reason=lap.verification_note))

    # Identity and time references must be declared/measured on both sides;
    # two missing values ('N/A' == 'N/A') never make a comparison eligible.
    from stintoryx.i18n import translate
    not_avail = {translate(lang, 'race_catalog.not_available') for lang in ('es-ES', 'en-US')} | {''}
    identity = (session_a.circuit_id, session_b.circuit_id, session_a.track_layout, session_b.track_layout,
                session_a.car_name, session_b.car_name)
    if (any((value or '').strip() in not_avail for value in identity)
            or None in (lap_a.gps_start_s, lap_a.gps_end_s, lap_b.gps_start_s, lap_b.gps_end_s)):
        return verdict('identity_or_time_unverified', tr('race_catalog.compare_identity_unverified'))
    if session_a.circuit_id.strip().casefold() != session_b.circuit_id.strip().casefold():
        return verdict('circuit_mismatch', tr('race_catalog.compare_circuit_mismatch').format(
            track_a=session_a.circuit_id, track_b=session_b.circuit_id), circuit=session_a.circuit_id)
    if session_a.track_layout.strip().casefold() != session_b.track_layout.strip().casefold():
        return verdict('layout_mismatch', tr('race_catalog.compare_layout_mismatch').format(
            layout_a=session_a.track_layout, layout_b=session_b.track_layout),
            track_layout=session_a.track_layout)
    if session_a.car_name.strip().casefold() != session_b.car_name.strip().casefold():
        return verdict('car_mismatch', tr('race_compare.car_mismatch').format(
            car_a=session_a.car_name, car_b=session_b.car_name))
    return ComparisonEligibility(
        eligible=True,
        reason_code='eligible',
        message=tr('race_catalog.compare_eligible').format(
            circuit=session_a.circuit_id, layout=session_a.track_layout
        ),
        lap_a_number=number_a,
        lap_b_number=number_b,
        circuit=session_a.circuit_id,
        track_layout=session_a.track_layout,
    )
