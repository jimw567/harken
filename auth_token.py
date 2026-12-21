"""Private persistent bearer credential; rotation is an explicit startup action.

No client storage, network operations, or credential output. The lifetime lock
prevents two servers sharing a state directory from keeping different tokens.
"""
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat


TOKEN_NAME = 'auth-token'
LOCK_NAME = 'auth-token.lock'
TOKEN_PATTERN = re.compile(r'[A-Za-z0-9_-]{43}')


class TokenDurabilityError(ValueError):
    """Credential installed, but its survival across a host crash is uncertain."""


class TokenStore:
    def __init__(self, directory, *, rotate=False):
        self.directory_fd = None
        self.lock_fd = None
        self.token = None
        try:
            root = Path(directory)
            if (not root.is_absolute() or root.is_symlink()
                    or root.resolve().is_relative_to(Path.home().resolve())):
                raise ValueError()
            self.directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self._private(os.fstat(self.directory_fd), directory=True)
            self.lock_fd = os.open(LOCK_NAME, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                                   0o600, dir_fd=self.directory_fd)
            self._private(os.fstat(self.lock_fd))
            # Never wait behind another live server, even on a different port.
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            old = self._read()
            if old is not None and not rotate:
                self.token = old
            else:
                token = secrets.token_urlsafe(32)
                if not TOKEN_PATTERN.fullmatch(token):
                    raise ValueError()
                self._write(token)
                self.token = token
        except TokenDurabilityError:
            self.close()
            raise
        except (OSError, ValueError, TypeError, UnicodeError):
            self.close()
            raise ValueError('Persistent authentication unavailable: use a private valid state directory and stop any server already using it') from None

    @staticmethod
    def _private(info, *, directory=False):
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        if (not kind(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
                or (not directory and info.st_nlink != 1)):
            raise ValueError()

    def _read(self):
        try:
            fd = os.open(TOKEN_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=self.directory_fd)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            self._private(before)
            if before.st_size != 44:
                raise ValueError()
            raw = stream.read(45)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError()
        text = raw.decode('ascii')
        if len(text) != 44 or not text.endswith('\n') or not TOKEN_PATTERN.fullmatch(text[:-1]):
            raise ValueError()
        return text[:-1]

    def _write(self, token):
        temporary = '.auth-token-' + secrets.token_hex(16)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=self.directory_fd)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write((token + '\n').encode('ascii'))
                stream.flush()
                os.fsync(stream.fileno())
            # Refuse unsafe or malformed existing credentials even during rotate.
            self._read()
            os.replace(temporary, TOKEN_NAME, src_dir_fd=self.directory_fd, dst_dir_fd=self.directory_fd)
            try:
                os.fsync(self.directory_fd)
            except OSError:
                raise TokenDurabilityError('A new authentication token was installed, but disk durability could not be confirmed. Startup stopped; preserve auth-token and restart normally without rotation to recover it.') from None
        finally:
            try:
                os.unlink(temporary, dir_fd=self.directory_fd)
            except FileNotFoundError:
                pass

    def close(self):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None
        if self.directory_fd is not None:
            os.close(self.directory_fd)
            self.directory_fd = None
