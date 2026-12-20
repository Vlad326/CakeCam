# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Enumerate DirectShow devices in OpenCV index order via ctypes COM calls. Mark virtual cameras
so the selector can skip them. The enumeration thread initializes its own COM apartment.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from dataclasses import dataclass
from typing import Optional

HRESULT = ctypes.c_long


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, s: str) -> "GUID":
        g = cls()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g))
        return g


CLSID_SystemDeviceEnum = "{62BE5D10-60EB-11d0-BD3B-00A0C911CE86}"
IID_ICreateDevEnum = "{29840822-5B84-11D0-BD3B-00A0C911CE86}"
CLSID_VideoInputDeviceCategory = "{860BB310-5D01-11d0-BD3B-00A0C911CE86}"
IID_IPropertyBag = "{55272A00-42CB-11CE-8135-00AA004BB851}"
CLSCTX_INPROC_SERVER = 1
COINIT_APARTMENTTHREADED = 2
VT_BSTR = 8


class VARIANT(ctypes.Structure):
    # Only the variant type and BSTR pointer are needed. Preserve VARIANT size.
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("ptr", ctypes.c_void_p), ("extra", ctypes.c_void_p)]


def _method(obj: ctypes.c_void_p, index: int, *argtypes):
    """Resolve a COM method by its vtable index."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, *argtypes)(vtbl[index])


def _release(obj: ctypes.c_void_p) -> None:
    if obj:
        _method(obj, 2)(obj)


@dataclass(frozen=True)
class CameraDevice:
    index: int        # OpenCV DirectShow index
    name: str
    virtual: bool     # Virtual device such as OBS Virtual Camera


def _is_virtual(name: str) -> bool:
    n = name.lower()
    return "obs" in n or "virtual" in n


def _enumerate() -> list[CameraDevice]:
    ole32 = ctypes.oledll.ole32
    init = ctypes.windll.ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    devices: list[CameraDevice] = []
    dev_enum = ctypes.c_void_p()
    enum_mon = ctypes.c_void_p()
    try:
        ole32.CoCreateInstance(ctypes.byref(GUID.parse(CLSID_SystemDeviceEnum)), None, CLSCTX_INPROC_SERVER,
                               ctypes.byref(GUID.parse(IID_ICreateDevEnum)), ctypes.byref(dev_enum))
        # CreateClassEnumerator occupies slot 3. S_FALSE means no cameras.
        hr = _method(dev_enum, 3, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD)(
            dev_enum, ctypes.byref(GUID.parse(CLSID_VideoInputDeviceCategory)), ctypes.byref(enum_mon), 0)
        if hr != 0 or not enum_mon:
            return devices
        iid_bag = GUID.parse(IID_IPropertyBag)
        index = 0
        while True:
            moniker = ctypes.c_void_p()
            fetched = wintypes.ULONG()
            # IEnumMoniker::Next = 3
            hr = _method(enum_mon, 3, wintypes.ULONG, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG))(
                enum_mon, 1, ctypes.byref(moniker), ctypes.byref(fetched))
            if hr != 0 or fetched.value == 0:
                break
            name = f"Camera {index}"
            bag = ctypes.c_void_p()
            # IMoniker::BindToStorage = 9
            hr = _method(moniker, 9, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
                         ctypes.POINTER(ctypes.c_void_p))(moniker, None, None, ctypes.byref(iid_bag), ctypes.byref(bag))
            if hr == 0 and bag:
                var = VARIANT()
                # IPropertyBag::Read = 3
                hr = _method(bag, 3, ctypes.c_wchar_p, ctypes.POINTER(VARIANT), ctypes.c_void_p)(
                    bag, "FriendlyName", ctypes.byref(var), None)
                if hr == 0 and var.vt == VT_BSTR and var.ptr:
                    name = ctypes.wstring_at(var.ptr)
                ctypes.windll.oleaut32.VariantClear(ctypes.byref(var))
                _release(bag)
            _release(moniker)
            devices.append(CameraDevice(index, name, _is_virtual(name)))
            index += 1
    except OSError as ex:
        print(f"WARNING: camera list unavailable: {ex}")
    finally:
        _release(enum_mon)
        _release(dev_enum)
        if init in (0, 1):   # Balance successful COM initialization, including S_FALSE.
            ctypes.windll.ole32.CoUninitialize()
    return devices


def list_cameras() -> list[CameraDevice]:
    """Enumerate synchronously on a dedicated COM thread. Return an empty list on failure."""
    result: list[CameraDevice] = []

    def run() -> None:
        result.extend(_enumerate())

    t = threading.Thread(target=run, name="ListCameras", daemon=True)
    t.start()
    t.join(timeout=5.0)
    return result


class CameraList:
    """Refresh devices in the background and expose the latest list."""

    def __init__(self) -> None:
        self.devices: list[CameraDevice] = []
        self.loaded = False
        self._thread: Optional[threading.Thread] = None

    def refresh(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return

        def run() -> None:
            self.devices = _enumerate()
            self.loaded = True

        self._thread = threading.Thread(target=run, name="ListCameras", daemon=True)
        self._thread.start()
