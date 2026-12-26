"""LIVE-SOURCE-01: read-only live source for Le Mans Ultimate (contract NEXO_LIVE/1).

LIVE_BLOCKED is a code gate on top of any setting: while it is True the reader refuses the game's mapping
(LMU_Data) and only reads private test mappings named Stintoryx-Test-*. Lifting it needs the owner's decision.
"""
CONTRACT = 'NEXO_LIVE/1'
LIVE_BLOCKED = True
# PIT-WALL-01: may the app open LMU_Data for ONE confirmed session (the reader process lifts the gate for itself
# and ends with it; nothing is stored)? False until the owner authorizes the Windows stint test: while False, a
# confirmation in the app cannot open the game's mapping and LIVE_BLOCKED holds exactly as before.
APP_SESSION_GRANTS = False
GAME_MAPPING = 'LMU_Data'
TEST_MAPPING_PREFIX = 'Stintoryx-Test-'
