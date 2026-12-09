"""사람마다 자기 Bedrock API 키를 넣어 쓴다. 그 키를 어디에 어떻게 두나.

- 프로그램 폴더에 두지 않는다. exe를 폴더째 나눠 주면 키도 같이 가 버린다.
  Windows 사용자 폴더(%APPDATA%\\Auto-Concur)에 둔다.
- Windows에서는 DPAPI(CryptProtectData)로 잠근다. 같은 Windows 계정으로
  로그인한 사람만 풀 수 있어서, 파일이 복사돼도 다른 PC·다른 계정에서는
  쓸 수 없다. 추가 패키지 없이 Windows에 들어 있는 기능이다.
- 다른 OS(개발·테스트)에서는 잠그지 않고 그 사용자만 읽게(600) 둔다.
- 화면·로그 어디에도 키 값을 찍지 않는다. 확인용으로는 끝 4자리만 보여 준다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ENV = "AWS_BEARER_TOKEN_BEDROCK"  # AWS 도구가 쓰는 이름. 설정돼 있으면 그것도 받는다.
_NAME = "bedrock-key.bin"


def folder() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return root / "Auto-Concur"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "auto-concur"


def _path() -> Path:
    return folder() / _NAME


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _call(func, data: bytes) -> bytes:
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = _Blob()
        if not func(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
            raise OSError("Windows 보호 저장소를 쓰지 못했습니다.")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)

    def _protect(data: bytes) -> bytes:
        return _call(ctypes.windll.crypt32.CryptProtectData, data)

    def _unprotect(data: bytes) -> bytes:
        return _call(ctypes.windll.crypt32.CryptUnprotectData, data)
else:
    def _protect(data: bytes) -> bytes:
        return data

    def _unprotect(data: bytes) -> bytes:
        return data


def save(key: str) -> None:
    key = key.strip()
    if not key:
        raise ValueError("API 키가 비어 있습니다.")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(_protect(key.encode("utf-8")))
    if sys.platform != "win32":
        os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def load() -> str:
    """저장된 키. 없으면 환경변수, 그것도 없으면 빈 문자열."""
    path = _path()
    if path.is_file():
        try:
            return _unprotect(path.read_bytes()).decode("utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return ""  # 다른 계정·PC에서 복사돼 온 파일. 다시 넣게 한다.
    return os.environ.get(ENV, "").strip()


def clear() -> None:
    _path().unlink(missing_ok=True)


def hint(key: str) -> str:
    """확인용 표시. 키 값은 끝 4자리만."""
    return f"…{key[-4:]}" if len(key) >= 8 else ("입력됨" if key else "")
