import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Depends, HTTPException, Request, WebSocket, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("KVM_DATA_DIR", str(BASE_DIR / "data")))
USERS_FILE = DATA_DIR / "users.json"
SECRET_FILE = DATA_DIR / ".jwt_secret"

TOKEN_TTL_SECONDS = int(os.environ.get("KVM_JWT_TTL", str(60 * 60 * 12)))  # 12 jam default
security_scheme = HTTPBearer(auto_error=False)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _load_or_create_secret() -> str:
    env_secret = os.environ.get("KVM_JWT_SECRET")
    if env_secret:
        return env_secret
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SECRET_FILE.exists():
        return SECRET_FILE.read_text(encoding="utf-8").strip()
    secret = secrets.token_hex(32)
    SECRET_FILE.write_text(secret, encoding="utf-8")
    try:
        os.chmod(SECRET_FILE, 0o600)
    except OSError:
        pass
    return secret


JWT_SECRET = _load_or_create_secret()


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 120_000)
    return f"pbkdf2_sha256${salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt_hex, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        candidate = hash_password(password, salt=salt_hex).split("$", 2)[2]
        return hmac.compare_digest(candidate, expected_hex)
    except Exception:
        return False


def create_access_token(username: str, role: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    now = int(time.time())
    payload = {
        "sub": username,
        "role": role,
        "iat": now,
        "exp": now + TOKEN_TTL_SECONDS,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Format token tidak valid")
        h_b64, p_b64, s_b64 = parts
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(s_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            raise ValueError("Signature token tidak valid")
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("Sesi login telah berakhir")
        return payload
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Token tidak valid atau kedaluwarsa: {exc}",
        )


class UserStore:
    def __init__(self, path: Path = USERS_FILE):
        self.path = path
        self._users: Dict[str, dict] = {}
        self._load()

    def _load(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._users = data if isinstance(data, dict) else {}
            except Exception:
                self._users = {}
        if not self._users:
            default_user = os.environ.get("KVM_ADMIN_USER", "admin")
            default_pass = os.environ.get("KVM_ADMIN_PASSWORD", "admin123")
            self._users[default_user] = {
                "username": default_user,
                "role": "admin",
                "full_name": "Administrator HaluBox",
                "password_hash": hash_password(default_pass),
                "created_at": int(time.time()),
                "active": True,
            }
            self._save()

    def _save(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._users, indent=2), encoding="utf-8")

    def authenticate(self, username: str, password: str) -> Optional[dict]:
        user = self._users.get(username)
        if not user or not user.get("active", True):
            return None
        if not verify_password(password, user["password_hash"]):
            return None
        return self._public(user)

    def get_user(self, username: str) -> Optional[dict]:
        u = self._users.get(username)
        return self._public(u) if u else None

    def list_users(self) -> List[dict]:
        return [self._public(u) for u in self._users.values()]

    def create_user(self, username: str, password: str, role: str = "operator", full_name: str = "") -> dict:
        if username in self._users:
            raise ValueError(f"Username '{username}' sudah terdaftar")
        if role not in ("admin", "operator", "viewer"):
            raise ValueError("Role harus salah satu dari: admin, operator, viewer")
        if len(password) < 6:
            raise ValueError("Password minimal 6 karakter")
        self._users[username] = {
            "username": username,
            "role": role,
            "full_name": full_name or username,
            "password_hash": hash_password(password),
            "created_at": int(time.time()),
            "active": True,
        }
        self._save()
        return self._public(self._users[username])

    def update_user(
        self,
        username: str,
        role: Optional[str] = None,
        full_name: Optional[str] = None,
        password: Optional[str] = None,
        active: Optional[bool] = None,
    ) -> dict:
        if username not in self._users:
            raise KeyError(f"User '{username}' tidak ditemukan")
        u = self._users[username]
        if role is not None:
            if role not in ("admin", "operator", "viewer"):
                raise ValueError("Role tidak valid")
            u["role"] = role
        if full_name is not None:
            u["full_name"] = full_name
        if password:
            if len(password) < 6:
                raise ValueError("Password minimal 6 karakter")
            u["password_hash"] = hash_password(password)
        if active is not None:
            u["active"] = active
        self._save()
        return self._public(u)

    def delete_user(self, username: str, actor_username: str) -> dict:
        if username not in self._users:
            raise KeyError(f"User '{username}' tidak ditemukan")
        if username == actor_username:
            raise ValueError("Tidak dapat menghapus akun yang sedang digunakan")
        admins = [k for k, v in self._users.items() if v.get("role") == "admin" and v.get("active", True)]
        if self._users[username].get("role") == "admin" and len(admins) <= 1:
            raise ValueError("Harus tersisa minimal satu akun admin aktif")
        del self._users[username]
        self._save()
        return {"deleted": username}

    @staticmethod
    def _public(u: dict) -> dict:
        return {
            "username": u["username"],
            "role": u["role"],
            "full_name": u.get("full_name", u["username"]),
            "created_at": u.get("created_at", 0),
            "active": u.get("active", True),
        }


user_store = UserStore()


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme),
) -> dict:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autentikasi diperlukan. Silakan login terlebih dahulu.",
        )
    payload = decode_access_token(credentials.credentials)
    user = user_store.get_user(payload.get("sub", ""))
    if not user or not user.get("active", True):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Akun tidak ditemukan atau dinonaktifkan.",
        )
    return user


def require_operator(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] not in ("admin", "operator"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akses ditolak: role 'viewer' hanya memiliki izin baca.",
        )
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akses ditolak: hanya administrator yang diizinkan.",
        )
    return user


def verify_ws_token(websocket: WebSocket) -> Optional[dict]:
    token = websocket.query_params.get("token")
    if not token:
        auth_header = websocket.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    if not token:
        return None
    try:
        payload = decode_access_token(token)
        user = user_store.get_user(payload.get("sub", ""))
        if not user or not user.get("active", True):
            return None
        return user
    except Exception:
        return None
