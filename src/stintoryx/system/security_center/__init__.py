"""SECURITY-SHIELD-01: Stintoryx's security, privacy and diagnostics centre for this PC (no Qt in this package).

One centre over what already exists, no parallel engines:
* Network  - Network Shield (core.network_shield): its effective state per device, plus DNS-leak checks.
* Security - read-only posture of this PC: Defender, firewall, UAC, Secure Boot, memory integrity, exposed
             services (RDP, SMBv1, Remote Assistance), updates, programs listening on every interface and
             programs that start with Windows; changes since the previous scan become alerts.
* Privacy  - read-only: advertising ID, diagnostic data, tailored experiences, activity history, location, and
             which apps used the camera or microphone recently (shown live, never stored).
* Devices  - this PC's devices reporting an error (Windows' own status), and the home devices of Network Shield.
* Security/Privacy Shield on DNS are more lists for the SAME engine (core.network_shield.config.LISTS), OFF by
  default; turning one on is the owner's decision.

Rules: nothing here changes Windows, the network or privacy settings; every finding says how to fix it and the
owner does it. Collection runs on demand (or once a day at Stintoryx start, never in Gaming Mode), in ONE hidden
PowerShell process at below-normal priority plus registry/psutil reads in process (~3.5 s measured). Stored
history keeps only levels and fingerprints (listening ports, startup entries), never camera/microphone use.
"""
from __future__ import annotations

from stintoryx.core.paths import USER_DIR

DATA_DIR = USER_DIR / 'data' / 'security_center'          # history.jsonl (PERSONAL: program names and paths)
LEVELS = ('ok', 'info', 'notice', 'warn', 'risk', 'unknown')
AREAS = ('network', 'security', 'privacy', 'devices')
