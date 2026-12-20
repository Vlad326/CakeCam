# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Run modal Windows file and folder pickers on a separate thread so video keeps updating. The
GUI polls result() once per frame.
"""

from __future__ import annotations

import ctypes
import os
import threading
import uuid
from ctypes import wintypes
from typing import Optional

OFN_NOCHANGEDIR = 0x00000008      # Preserve the working directory.
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_EXPLORER = 0x00080000
OFN_ALLOWMULTISELECT = 0x00000200
MAX_PATH_W = 32768

# COM constants for IFileOpenDialog
FOS_PICKFOLDERS = 0x00000020
FOS_FORCEFILESYSTEM = 0x00000040
SIGDN_FILESYSPATH = 0x80058000

class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]
    def __init__(self, uuid_str):
        u = uuid.UUID(uuid_str)
        self.Data1 = u.time_low
        self.Data2 = u.time_mid
        self.Data3 = u.time_hi_version
        for i, b in enumerate(u.bytes[8:]):
            self.Data4[i] = b

CLSID_FileOpenDialog = GUID('{DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7}')
IID_IFileOpenDialog = GUID('{d57c7288-d4ad-4768-be02-9d969532d960}')
IID_IShellItem = GUID('{43826d1e-e718-42ee-bc55-a1e261c37bfe}')

class IFileDialogVtbl(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", ctypes.c_void_p), ("AddRef", ctypes.c_void_p), ("Release", ctypes.c_void_p),
        ("Show", ctypes.c_void_p), ("SetFileTypes", ctypes.c_void_p), ("SetFileTypeIndex", ctypes.c_void_p),
        ("GetFileTypeIndex", ctypes.c_void_p), ("Advise", ctypes.c_void_p), ("Unadvise", ctypes.c_void_p),
        ("SetOptions", ctypes.c_void_p), ("GetOptions", ctypes.c_void_p), ("SetDefaultFolder", ctypes.c_void_p),
        ("SetFolder", ctypes.c_void_p), ("GetFolder", ctypes.c_void_p), ("GetCurrentSelection", ctypes.c_void_p),
        ("SetFileName", ctypes.c_void_p), ("GetFileName", ctypes.c_void_p), ("SetTitle", ctypes.c_void_p),
        ("SetOkButtonLabel", ctypes.c_void_p), ("SetFileNameLabel", ctypes.c_void_p), ("GetResult", ctypes.c_void_p),
        ("AddPlace", ctypes.c_void_p), ("SetDefaultExtension", ctypes.c_void_p), ("Close", ctypes.c_void_p),
        ("SetClientGuid", ctypes.c_void_p), ("ClearClientData", ctypes.c_void_p), ("SetFilter", ctypes.c_void_p),
    ]

class IFileOpenDialogVtbl(IFileDialogVtbl):
    _fields_ = [
        ("GetResults", ctypes.c_void_p), ("GetSelectedItems", ctypes.c_void_p)
    ]

class IFileOpenDialogStruct(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(IFileOpenDialogVtbl))]

class IShellItemVtbl(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", ctypes.c_void_p), ("AddRef", ctypes.c_void_p), ("Release", ctypes.c_void_p),
        ("BindToHandler", ctypes.c_void_p), ("GetParent", ctypes.c_void_p), ("GetDisplayName", ctypes.c_void_p),
        ("GetAttributes", ctypes.c_void_p), ("Compare", ctypes.c_void_p),
    ]

class IShellItemStruct(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(IShellItemVtbl))]

class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD),
        ("hwndOwner", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE),
        ("lpstrFilter", wintypes.LPCWSTR),
        ("lpstrCustomFilter", wintypes.LPWSTR),
        ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD),
        ("lpstrFile", wintypes.LPWSTR),
        ("nMaxFile", wintypes.DWORD),
        ("lpstrFileTitle", wintypes.LPWSTR),
        ("nMaxFileTitle", wintypes.DWORD),
        ("lpstrInitialDir", wintypes.LPCWSTR),
        ("lpstrTitle", wintypes.LPCWSTR),
        ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD),
        ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", wintypes.LPCWSTR),
        ("lCustData", wintypes.LPARAM),
        ("lpfnHook", ctypes.c_void_p),
        ("lpTemplateName", wintypes.LPCWSTR),
        ("pvReserved", ctypes.c_void_p),
        ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]


def _filter_string(filters: list[tuple[str, str]]) -> str:
    parts = []
    for name, pattern in filters:
        parts += [f"{name} ({pattern})", pattern]
    return "\0".join(parts) + "\0\0"


def ask_open_file(title: str, filters: list[tuple[str, str]], initial: str = "",
                  owner_title: str = "", multi: bool = False):
    buf = ctypes.create_unicode_buffer(MAX_PATH_W)
    initial_dir = None
    if initial:
        if os.path.isfile(initial):
            buf.value = os.path.basename(initial)
            initial_dir = os.path.dirname(os.path.abspath(initial))
        elif os.path.isdir(initial):
            initial_dir = initial
    filt = ctypes.create_unicode_buffer(_filter_string(filters))

    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = ctypes.windll.user32.FindWindowW(None, owner_title) if owner_title else None
    ofn.lpstrFilter = ctypes.cast(filt, wintypes.LPCWSTR)
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = MAX_PATH_W
    ofn.lpstrInitialDir = initial_dir
    ofn.lpstrTitle = title
    ofn.Flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR
    if multi:
        ofn.Flags |= OFN_ALLOWMULTISELECT

    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
        if not multi:
            return buf.value
        parts = ctypes.wstring_at(ctypes.addressof(buf), MAX_PATH_W).split("\0")
        parts = parts[:parts.index("")] if "" in parts else parts
        if len(parts) == 1:
            return parts
        return [os.path.join(parts[0], name) for name in parts[1:]]
    err = ctypes.windll.comdlg32.CommDlgExtendedError()
    if err:
        print(f"WARNING: open file dialog failed, CommDlgExtendedError = {err:#x}")
    return [] if multi else None


def ask_folder(title: str, initial: str = "", owner_title: str = "") -> Optional[str]:
    """Open the native IFileOpenDialog folder picker."""
    ole32 = ctypes.windll.ole32
    ole32.OleInitialize(None)

    try:
        dialog_ptr = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_FileOpenDialog), None, 1, # CLSCTX_INPROC_SERVER
            ctypes.byref(IID_IFileOpenDialog), ctypes.byref(dialog_ptr)
        )
        if hr != 0:
            return None

        dialog = ctypes.cast(dialog_ptr, ctypes.POINTER(IFileOpenDialogStruct))

        try:
            # SetOptions(FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM)
            set_options = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(IFileOpenDialogStruct), ctypes.c_uint32)(dialog.contents.lpVtbl.contents.SetOptions)
            set_options(dialog, FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM)

            if title:
                set_title = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(IFileOpenDialogStruct), ctypes.c_wchar_p)(dialog.contents.lpVtbl.contents.SetTitle)
                set_title(dialog, title)

            # SetFolder(initial)
            if initial and os.path.isdir(initial):
                shell32 = ctypes.windll.shell32
                shell32.SHCreateItemFromParsingName.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
                shell32.SHCreateItemFromParsingName.restype = ctypes.c_long
                item_ptr = ctypes.c_void_p()
                if shell32.SHCreateItemFromParsingName(initial, None, ctypes.byref(IID_IShellItem), ctypes.byref(item_ptr)) == 0:
                    item = ctypes.cast(item_ptr, ctypes.POINTER(IShellItemStruct))
                    set_folder = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(IFileOpenDialogStruct), ctypes.POINTER(IShellItemStruct))(dialog.contents.lpVtbl.contents.SetFolder)
                    set_folder(dialog, item)
                    release_item = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.POINTER(IShellItemStruct))(item.contents.lpVtbl.contents.Release)
                    release_item(item)

            # Show
            hwnd = ctypes.windll.user32.FindWindowW(None, owner_title) if owner_title else None
            show = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(IFileOpenDialogStruct), wintypes.HWND)(dialog.contents.lpVtbl.contents.Show)
            hr = show(dialog, hwnd)
            if hr != 0:
                return None

            # GetResult
            item_ptr = ctypes.POINTER(IShellItemStruct)()
            get_result = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(IFileOpenDialogStruct), ctypes.POINTER(ctypes.POINTER(IShellItemStruct)))(dialog.contents.lpVtbl.contents.GetResult)
            hr = get_result(dialog, ctypes.byref(item_ptr))
            if hr != 0:
                return None

            try:
                # GetDisplayName(SIGDN_FILESYSPATH, &psz_path)
                psz_path = ctypes.c_wchar_p()
                get_name = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(IShellItemStruct), ctypes.c_uint32, ctypes.POINTER(ctypes.c_wchar_p))(item_ptr.contents.lpVtbl.contents.GetDisplayName)
                hr = get_name(item_ptr, SIGDN_FILESYSPATH, ctypes.byref(psz_path))
                if hr == 0 and psz_path.value:
                    path = psz_path.value
                    ole32.CoTaskMemFree(psz_path)
                    return path
            finally:
                release_item = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.POINTER(IShellItemStruct))(item_ptr.contents.lpVtbl.contents.Release)
                release_item(item_ptr)
        finally:
            release_dialog = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.POINTER(IFileOpenDialogStruct))(dialog.contents.lpVtbl.contents.Release)
            release_dialog(dialog)
    finally:
        ole32.OleUninitialize()


class FileDialog:
    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._result: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def open(self, title: str, filters: list[tuple[str, str]], initial: str = "", owner_title: str = "",
             multi: bool = False) -> None:
        if self.is_open:
            return
        def run() -> None:
            path = ask_open_file(title, filters, initial, owner_title, multi)
            if path:
                with self._lock:
                    self._result = path
        self._thread = threading.Thread(target=run, name="FileDialog", daemon=True)
        self._thread.start()

    def result(self) -> Optional[str]:
        with self._lock:
            path, self._result = self._result, None
        return path


class FolderDialog:
    def __init__(self) -> None:
        self._thread: Optional[threading.Thread] = None
        self._result: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def open(self, title: str, initial: str = "", owner_title: str = "") -> None:
        if self.is_open:
            return
        def run() -> None:
            path = ask_folder(title, initial, owner_title)
            if path:
                with self._lock:
                    self._result = path
        self._thread = threading.Thread(target=run, name="FolderDialog", daemon=True)
        self._thread.start()

    def result(self) -> Optional[str]:
        with self._lock:
            path, self._result = self._result, None
        return path