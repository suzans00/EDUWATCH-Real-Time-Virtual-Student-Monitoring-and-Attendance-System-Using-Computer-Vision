"""
LiveKit access tokens (JWT, HS256) — written with the standard library so no
extra package is needed (the official SDK pins a protobuf version that clashes
with MediaPipe).

Token format: https://docs.livekit.io/home/get-started/authentication/
"""
import base64
import hashlib
import hmac
import json
import time

from flask import current_app


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


def enabled() -> bool:
    c = current_app.config
    if c['VIDEO_MODE'] == 'p2p':
        return False
    return bool(c['LIVEKIT_URL'] and c['LIVEKIT_API_KEY'] and c['LIVEKIT_API_SECRET'])


def room_name(session_id: int) -> str:
    return f'eduwatch-session-{int(session_id)}'


def make_token(api_key, api_secret, identity, name, room, *, admin=False, metadata=None, ttl=6 * 3600, now=None):
    now = int(now or time.time())
    payload = {
        'iss': api_key, 'sub': identity, 'nbf': now - 10, 'exp': now + ttl, 'jti': f'{identity}-{now}',
        'name': name,
        'metadata': json.dumps(metadata or {}),
        'video': {
            'room': room, 'roomJoin': True, 'canPublish': True, 'canSubscribe': True,
            'canPublishData': True, 'canUpdateOwnMetadata': False, 'roomAdmin': bool(admin),
        },
    }
    header = {'alg': 'HS256', 'typ': 'JWT'}
    signing_input = f"{_b64(json.dumps(header, separators=(',', ':')).encode())}." \
                    f"{_b64(json.dumps(payload, separators=(',', ':')).encode())}"
    sig = hmac.new(api_secret.encode(), signing_input.encode(), hashlib.sha256).digest()
    return f'{signing_input}.{_b64(sig)}'


def token_for(session_id, user):
    """Token for the logged-in user to join a meeting room."""
    c = current_app.config
    return make_token(c['LIVEKIT_API_KEY'], c['LIVEKIT_API_SECRET'], identity=f"u{user['id']}", name=user['name'],
                      room=room_name(session_id), admin=user['role'] == 'instructor',
                      metadata={'userId': user['id'], 'role': user['role'], 'color': user.get('color')})


def turn_credentials(secret, user_id, ttl, now=None):
    """Time-limited TURN login (coturn "use-auth-secret", the TURN REST API scheme):
    username = "<expiry unix time>:<user id>", password = base64(HMAC-SHA1(secret, username))."""
    import base64
    import hashlib
    import hmac
    import time
    username = f'{int((now or time.time()) + ttl)}:{user_id or "guest"}'
    password = base64.b64encode(hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()).decode()
    return username, password


def ice_servers():
    """STUN/TURN list for the peer-to-peer mode. When direct connections are impossible even with TURN,
    the meeting still works through the EDUWatch relay (video and audio over the existing WebSocket)."""
    from .security import uid
    c = current_app.config
    servers = [{'urls': c['STUN_URLS']}] if c['STUN_URLS'] else []
    if c['TURN_URL']:
        urls = [u.strip() for u in c['TURN_URL'].split(',') if u.strip()]
        if c.get('TURN_SECRET'):
            user, password = turn_credentials(c['TURN_SECRET'], uid(), c.get('TURN_TTL', 43200))
        else:
            user, password = c['TURN_USERNAME'], c['TURN_PASSWORD']
        servers.append({'urls': urls, 'username': user, 'credential': password})
    return servers
