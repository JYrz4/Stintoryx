"""LIVE-SOURCE-01 L0: read-only views of a named shared-memory block.

Win32View opens an EXISTING mapping with FILE_MAP_READ only: it never creates the object, never writes, never
takes the SDK coordination lock and never waits on (or consumes) the game's events. Only the calls in
WIN32_CALLS are ever made (checked by tests). BufferView offers the same copy() over bytes for offline QA.
Same access rules as scripts/probe_lmu_live.py (kept unchanged: it is a separate, owner-validated tool).
"""
from __future__ import annotations

import ctypes

FILE_MAP_READ = 0x0004
WIN32_CALLS = ('OpenFileMappingW', 'MapViewOfFile', 'VirtualQuery', 'UnmapViewOfFile', 'CloseHandle')


class _MemoryBasicInformation(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                ('AllocationProtect', ctypes.c_uint32), ('PartitionId', ctypes.c_uint16),
                ('RegionSize', ctypes.c_size_t), ('State', ctypes.c_uint32), ('Protect', ctypes.c_uint32),
                ('Type', ctypes.c_uint32)]


class BufferView:
    """copy() over an in-memory buffer (offline replay and tests)."""

    def __init__(self, buffer):
        self._buffer = buffer
        self.size = ctypes.sizeof(buffer) if isinstance(buffer, ctypes.Structure) else len(buffer)

    def copy(self, offset, size):
        if offset < 0 or size < 0 or offset + size > self.size:
            raise ValueError('out_of_range')
        return ctypes.string_at(ctypes.addressof(self._buffer) + offset, size) \
            if isinstance(self._buffer, ctypes.Structure) else bytes(self._buffer[offset:offset + size])

    def close(self):
        self._buffer = None


class ReadOnlyMapping:
    """An existing named mapping, mapped whole and read-only. Raises OSError(winerror) on failure.

    It has no gate of its own: whoever opens the game's mapping checks its authorization first (Win32View below,
    stintoryx.overlay.lmu_source).
    """

    def __init__(self, name):
        from ctypes import wintypes as w
        api = ctypes.WinDLL('kernel32', use_last_error=True)
        signatures = {
            'OpenFileMappingW': ([w.DWORD, w.BOOL, w.LPCWSTR], w.HANDLE),
            'MapViewOfFile': ([w.HANDLE, w.DWORD, w.DWORD, w.DWORD, ctypes.c_size_t], ctypes.c_void_p),
            'VirtualQuery': ([ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t], ctypes.c_size_t),
            'UnmapViewOfFile': ([ctypes.c_void_p], w.BOOL),
            'CloseHandle': ([w.HANDLE], w.BOOL),
        }
        for call, (args, result) in signatures.items():
            fn = getattr(api, call)
            fn.argtypes, fn.restype = args, result
        self._api, self._handle, self._view = api, None, None
        self.size = 0
        self._handle = self._checked(api.OpenFileMappingW(FILE_MAP_READ, False, name))
        try:
            self._view = self._checked(api.MapViewOfFile(self._handle, FILE_MAP_READ, 0, 0, 0))
            info = _MemoryBasicInformation()
            self._checked(api.VirtualQuery(self._view, ctypes.byref(info), ctypes.sizeof(info)))
            self.size = int(info.RegionSize)          # page-rounded size of what the producer mapped
        except OSError:
            self.close()
            raise

    def _checked(self, value):
        if not value:
            raise OSError(ctypes.get_last_error(), 'win32')   # numeric error only, no system text
        return value

    def copy(self, offset, size):
        if self._view is None or offset < 0 or size < 0 or offset + size > self.size:
            raise ValueError('out_of_range')
        # shortcut: no SDK lock (decision D1 pending), so a copy may straddle a game update ('unlocked_unverified').
        return ctypes.string_at(self._view + offset, size)

    def close(self):
        view, self._view = self._view, None
        handle, self._handle = self._handle, None
        if view:
            self._api.UnmapViewOfFile(view)
        if handle:
            self._api.CloseHandle(handle)


class Win32View(ReadOnlyMapping):
    """The LIVE source's view: LMU_Data is refused while LIVE_BLOCKED holds."""

    def __init__(self, name):
        from stintoryx import live
        if name == live.GAME_MAPPING and live.LIVE_BLOCKED:
            raise PermissionError(13, 'live_blocked')     # checked before any Win32 call
        super().__init__(name)
