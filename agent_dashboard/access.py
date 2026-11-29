"""The door for requests that come from the internet: each must carry a token signed by Cloudflare Access.

Cloudflare puts its login in front of the public address and adds the header Cf-Access-Jwt-Assertion to what
it lets through. The header alone proves nothing (anyone who reaches the port can write one), so the
signature is checked here against the keys Cloudflare publishes for the team, and then the audience, the
issuer, the times and the e-mail. Standard library only: verifying an RS256 signature needs no secret.
"""

import base64
import hashlib
import json
import threading
import time
import urllib.request

from .store import CFG

PUBLIC = CFG.get("public") or {}
HOST = str(PUBLIC.get("host") or "").lower()  # the public address, e.g. agents.example.com
TEAM = str(PUBLIC.get("team") or "")  # Cloudflare One team name: <team>.cloudflareaccess.com
AUD = str(PUBLIC.get("aud") or "")  # Application Audience (AUD) Tag of the Access application
EMAILS = {str(e).lower() for e in PUBLIC.get("emails") or []}  # who may come in
PORT = int(PUBLIC.get("port", 8788))  # the tunnel points here; it is bound to 127.0.0.1 only
CERTS_URL = PUBLIC.get("certs_url") or f"https://{TEAM}.cloudflareaccess.com/cdn-cgi/access/certs"
ISSUER = PUBLIC.get("issuer") or f"https://{TEAM}.cloudflareaccess.com"
# Issuers accepted besides the team's own, e.g. the address the team had before it was renamed. Their keys are read too.
ISSUERS = {ISSUER, *(str(i).rstrip("/") for i in PUBLIC.get("issuers") or [])}
CERT_URLS = [CERTS_URL, *(f"{i}/cdn-cgi/access/certs" for i in sorted(ISSUERS - {ISSUER}))]
HEADER = "Cf-Access-Jwt-Assertion"
LEEWAY = 60  # seconds of clock difference allowed
REFETCH = 60  # seconds between two reads of the keys: an unknown key id must not turn into a flood of requests
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")  # DigestInfo of SHA-256, RFC 8017 section 9.2
KEYS = {"at": 0.0, "by_kid": {}}
KEYS_LOCK = threading.Lock()  # requests that come during a read wait for its keys instead of finding none


def ready():
    """True when everything the public door needs is configured. Without it the door is not opened at all."""
    return bool(HOST and TEAM and AUD and EMAILS)


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def fetch_keys():
    """Cloudflare's current signing keys: key id -> (modulus, exponent). Read again at most once per REFETCH."""
    with KEYS_LOCK:
        if time.monotonic() - KEYS["at"] < REFETCH and KEYS["at"]:
            return KEYS["by_kid"]
        KEYS["at"], found = time.monotonic(), {}
        for url in CERT_URLS:
            try:
                with urllib.request.urlopen(url, timeout=10) as res:
                    keys = json.loads(res.read()).get("keys") or []
                found |= {
                    k["kid"]: (int.from_bytes(unb64(k["n"]), "big"), int.from_bytes(unb64(k["e"]), "big"))
                    for k in keys if k.get("kty") == "RSA" and k.get("kid") and k.get("n") and k.get("e")
                }
            except Exception as exc:
                print(f"access keys not read from {url}: {exc!r}", flush=True)
        if found:  # when nothing could be read the keys held so far stay in use
            KEYS["by_kid"] = found
        return KEYS["by_kid"]


def signed(message, signature, key):
    """RSASSA-PKCS1-v1_5 with SHA-256: the signature, raised to the public exponent, must be the padded digest exactly."""
    modulus, exponent = key
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size or modulus.bit_length() < 2040:
        return False
    digest = SHA256_PREFIX + hashlib.sha256(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return pow(int.from_bytes(signature, "big"), exponent, modulus).to_bytes(size, "big") == expected


def short(value):
    """A claim as it may be written to the log: it comes from the request, so it is cut and quoted."""
    return repr(str(value)[:120])


def judge(token, now=None):
    """(e-mail, None) for a valid token, (None, why not) otherwise. The reason is for the log: it never holds the token."""
    if not token:
        return None, "로그인 토큰 없음"
    try:
        head, body, mark = token.split(".")
        header, claims = json.loads(unb64(head)), json.loads(unb64(body))
        if header.get("alg") != "RS256":  # 'none' and the shared-secret algorithms are not accepted
            return None, f"서명 방식이 RS256이 아님: {short(header.get('alg'))}"
        keys = KEYS["by_kid"] if header.get("kid") in KEYS["by_kid"] else fetch_keys()
        key = keys.get(header.get("kid"))
        if not key:
            return None, f"모르는 서명 키 {short(header.get('kid'))} (토큰에 적힌 발급자 {short(claims.get('iss'))}, 검증 전 값)"
        if not signed(f"{head}.{body}".encode(), unb64(mark), key):
            return None, "서명 불일치"
        now = time.time() if now is None else now
        audience = claims.get("aud") if isinstance(claims.get("aud"), list) else [claims.get("aud")]
        email = str(claims.get("email") or "").lower()
        if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] <= now - LEEWAY:
            return None, "만료됨"
        if claims.get("nbf", 0) > now + LEEWAY:
            return None, "아직 유효하지 않음"
        if AUD not in audience:
            return None, f"대상(AUD) 불일치: 토큰 {short(audience)}"
        if claims.get("iss") not in ISSUERS:
            return None, f"발급자 불일치: 토큰 {short(claims.get('iss'))}, 허용 {sorted(ISSUERS)}"
        if email not in EMAILS:
            return None, f"허용되지 않은 이메일: {short(email)}"
        return email, None
    except Exception as exc:  # anything odd about the token is a refusal, never an error
        return None, f"토큰을 읽을 수 없음 ({type(exc).__name__})"


def who(token, now=None):
    """The e-mail a valid token was issued to, or None."""
    return judge(token, now)[0]
