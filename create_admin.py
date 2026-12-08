from getpass import getpass
import os
import sys
from pathlib import Path
from collections.abc import Callable

from pydantic import ValidationError
from sqlalchemy import func

from app.core.security import hash_password
from app.db import SessionLocal, engine
from app.models import User
from app.schemas import UserCreate


def _collect_password(prompt: str, read_character: Callable[[], str]) -> str:
    sys.stderr.write(prompt)
    sys.stderr.flush()
    password: list[str] = []
    try:
        while True:
            character = read_character()
            if character in ("\r", "\n"):
                break
            if character == "\003":
                raise KeyboardInterrupt
            if character == "\b":
                if password:
                    password.pop()
            else:
                password.append(character)
    finally:
        sys.stderr.write("\n")
        sys.stderr.flush()

    return "".join(password)


def _read_windows_password(prompt: str) -> str:
    try:
        is_interactive = sys.stdin.isatty()
    except (OSError, ValueError):
        is_interactive = False
    if not is_interactive:
        raise RuntimeError(
            "Password input requires an interactive Windows terminal; stdin is redirected."
        )

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_std_handle = kernel32.GetStdHandle
    get_std_handle.argtypes = [wintypes.DWORD]
    get_std_handle.restype = wintypes.HANDLE
    get_console_mode = kernel32.GetConsoleMode
    get_console_mode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    get_console_mode.restype = wintypes.BOOL
    set_console_mode = kernel32.SetConsoleMode
    set_console_mode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    set_console_mode.restype = wintypes.BOOL
    read_console = kernel32.ReadConsoleW
    read_console.argtypes = [
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    read_console.restype = wintypes.BOOL

    handle = get_std_handle(0xFFFFFFF6)
    mode = wintypes.DWORD()
    if not handle or not get_console_mode(handle, ctypes.byref(mode)):
        raise RuntimeError(
            "Password input requires an interactive Windows console; stdin is redirected."
        ) from ctypes.WinError(ctypes.get_last_error())

    echo_input = 0x0004
    line_input = 0x0002
    processed_input = 0x0001
    hidden_mode = mode.value & ~(echo_input | line_input | processed_input)
    if not set_console_mode(handle, hidden_mode):
        raise RuntimeError("Could not disable Windows console echo.") from ctypes.WinError(
            ctypes.get_last_error()
        )

    def read_character() -> str:
        buffer = ctypes.create_unicode_buffer(2)
        characters_read = wintypes.DWORD()
        if not read_console(
            handle,
            buffer,
            1,
            ctypes.byref(characters_read),
            None,
        ):
            raise RuntimeError("Could not read from the Windows console.") from ctypes.WinError(
                ctypes.get_last_error()
            )
        if characters_read.value != 1:
            raise RuntimeError("The Windows console returned no password input.")
        return buffer[0]

    try:
        return _collect_password(prompt, read_character)
    finally:
        if not set_console_mode(handle, mode.value):
            raise RuntimeError("Could not restore Windows console input mode.") from ctypes.WinError(
                ctypes.get_last_error()
            )


def read_password(prompt: str) -> str:
    if os.name == "nt":
        return _read_windows_password(prompt)
    return getpass(prompt)


def main() -> None:
    expected_database = Path(__file__).resolve().with_name("content_hunter.db")
    configured_database = engine.url.database

    if engine.url.get_backend_name() != "sqlite" or configured_database is None:
        raise SystemExit("Configured database must be the local SQLite database.")

    configured_path = Path(configured_database)
    if not configured_path.is_absolute():
        configured_path = Path.cwd() / configured_path
    if configured_path.resolve() != expected_database or not expected_database.is_file():
        raise SystemExit("Run from the backend folder with content_hunter.db configured.")

    email = input("Admin email: ").strip()
    full_name = input("Full name: ").strip()
    password = read_password("Password: ")
    password_confirmation = read_password("Confirm password: ")

    if password != password_confirmation:
        raise SystemExit("Passwords do not match.")

    try:
        user_data = UserCreate(
            email=email,
            password=password,
            full_name=full_name,
        )
    except ValidationError:
        raise SystemExit("Invalid email, full name, or password (minimum 8 characters).") from None

    with SessionLocal.begin() as db:
        existing_user = (
            db.query(User.id)
            .filter(func.lower(User.email) == str(user_data.email).lower())
            .first()
        )
        if existing_user:
            raise SystemExit("That email already exists; no account was changed.")

        db.add(
            User(
                email=str(user_data.email),
                password_hash=hash_password(user_data.password),
                full_name=user_data.full_name,
                language=user_data.language,
                timezone=user_data.timezone,
                role="admin",
                is_active=True,
            )
        )

    print(f"Created active administrator account for {user_data.email}.")


if __name__ == "__main__":
    main()
