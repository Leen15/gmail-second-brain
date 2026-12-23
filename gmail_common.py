"""Shared Gmail helpers: read-only OAuth, quota limiter, retries."""
import os, sys, time

SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']
BURST_UNITS = 200
MIN_BUDGET = 1000


class Limiter:
    """Per-second and adaptive per-minute budget of quota units."""
    def __init__(self, per_minute): self.events = []; self.budget = per_minute; self.ceiling = per_minute
    def _used(self, now, window): return sum(u for t, u in self.events if now - t < window)
    def spend(self, units):
        while True:
            now = time.monotonic(); self.events = [(t, u) for t, u in self.events if now - t < 60]
            if self._used(now, 1) + units <= BURST_UNITS and self._used(now, 60) + units <= self.budget: break
            time.sleep(0.1)
        self.events.append((time.monotonic(), units))
    def throttled(self):
        self.budget = max(MIN_BUDGET, int(self.budget * 0.8))
        print(f'Per-minute budget lowered to {self.budget} units', file=sys.stderr, flush=True)
    def succeeded(self): self.budget = min(self.ceiling, self.budget + 25)


def is_retryable(e):
    # Gmail reports per-minute quota exhaustion as 403, not 429.
    status = e.resp.status
    return status in (429, 500, 502, 503, 504) or (status == 403 and ('rateLimitExceeded' in str(e) or 'Quota exceeded' in str(e)))


def call(fn, limiter, units):
    from googleapiclient.errors import HttpError
    for attempt in range(10):
        limiter.spend(units)
        try:
            result = fn(); limiter.succeeded(); return result
        except HttpError as e:
            if not is_retryable(e): raise
            limiter.throttled(); time.sleep(min(60, 5 * 2 ** attempt))
    raise RuntimeError('Too many transient Gmail API errors')


def save_token(path, creds):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f: f.write(creds.to_json())
    os.chmod(path, 0o600)


def authorize(base):
    """Open the browser once and store a read-only token inside the data folder."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    secrets = base / 'credentials.json'
    if not secrets.exists(): sys.exit(f'Missing {secrets}: see README, step 1.')
    creds = InstalledAppFlow.from_client_secrets_file(str(secrets), SCOPES).run_local_server(port=0)
    save_token(base / 'gmail-oauth-token.json', creds)


def service_for(base):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    tokenfile = base / 'gmail-oauth-token.json'
    if not tokenfile.exists(): sys.exit('Not authorized yet: run "gmail_census.py --data <folder> auth" first.')
    creds = Credentials.from_authorized_user_file(str(tokenfile), SCOPES)
    if not creds.valid:
        try: creds.refresh(Request())
        except RefreshError: sys.exit('Google authorization expired: run the "auth" command again, then repeat this one.')
        save_token(tokenfile, creds)
    return build('gmail', 'v1', credentials=creds, cache_discovery=False)
