"""Small wrapper around the YouTube Data API v3.

Why a wrapper instead of calling requests directly everywhere:
  * one place to count quota units, so every run can log what it spent
  * one place for retries with backoff (transient 5xx / rate-limit errors happen)
  * fail loudly and early when the API key is missing or rejected, instead of
    silently writing empty snapshots
"""

import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_URL = "https://www.googleapis.com/youtube/v3"

# Approximate quota cost per call (units), from the official quota table:
# https://developers.google.com/youtube/v3/determine_quota_cost
# search.list (100 units) is deliberately missing: this project never uses it.
QUOTA_COST = {
    "channels": 1,
    "playlistItems": 1,
    "videos": 1,
    "commentThreads": 1,
}

# HTTP codes worth retrying: rate limiting and server-side hiccups.
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

# Error "reasons" that mean the key itself is the problem. Retrying won't help.
FATAL_REASONS = {"keyInvalid", "keyExpired", "accessNotConfigured", "forbidden",
                 "quotaExceeded", "dailyLimitExceeded", "API_KEY_SERVICE_BLOCKED"}


class YouTubeAPIError(RuntimeError):
    """Raised when a call fails for good (bad key, quota gone, bad request).

    `reason` is Google's machine-readable code (e.g. "commentsDisabled"), so callers
    can skip expected failures without string-matching the message.
    """

    def __init__(self, message, reason="", status=None):
        super().__init__(message)
        self.reason = reason
        self.status = status


class YouTubeClient:
    def __init__(self, api_key=None, max_retries=4, timeout=30):
        if api_key is None:
            # Load .env from the repo root (one level up from ingest/), so the
            # scripts work no matter which folder they are run from.
            load_dotenv(Path(__file__).resolve().parents[1] / ".env")
            api_key = os.getenv("YOUTUBE_API_KEY", "").strip()
        if not api_key:
            raise YouTubeAPIError(
                "YOUTUBE_API_KEY is not set. Add it to .env locally, "
                "or as a repository secret in GitHub Actions."
            )
        self.api_key = api_key
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = requests.Session()
        self.quota_used = 0   # estimated units spent by this client
        self.calls = 0

    def get(self, endpoint, **params):
        """GET one page from an endpoint, e.g. get("channels", part="snippet", id="...")."""
        if endpoint not in QUOTA_COST:
            raise ValueError(f"Endpoint '{endpoint}' is not allowed (search.list is banned).")
        params["key"] = self.api_key
        url = f"{BASE_URL}/{endpoint}"

        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                # Network blip: back off and try again.
                if attempt == self.max_retries:
                    raise YouTubeAPIError(f"Network error calling {endpoint}: {exc}", "network") from exc
                self._sleep(attempt)
                continue

            # Google counts quota for every request it receives, even failed ones.
            self.calls += 1
            self.quota_used += QUOTA_COST[endpoint]

            if resp.status_code == 200:
                return resp.json()

            reason, message = self._error_details(resp)
            msg = f"{endpoint} failed ({resp.status_code} {reason}): {message}"
            if reason in FATAL_REASONS or resp.status_code in (400, 401):
                raise YouTubeAPIError(msg, reason, resp.status_code)
            if resp.status_code in RETRYABLE_STATUS and attempt < self.max_retries:
                self._sleep(attempt)
                continue
            raise YouTubeAPIError(msg, reason, resp.status_code)

    @staticmethod
    def paginate(self, endpoint, **params):
        """Yield every item across all pages (follows nextPageToken)."""
        while True:
            data = self.get(endpoint, **params)
            yield from data.get("items", [])
            token = data.get("nextPageToken")
            if not token:
                return
            params["pageToken"] = token

    @staticmethod
    def _error_details(resp):
        """Pull the machine-readable reason out of a Google API error body."""
        try:
            err = resp.json().get("error", {})
            reason = (err.get("errors") or [{}])[0].get("reason", "") or err.get("status", "")
            return reason, err.get("message", resp.text[:200])
        except ValueError:
            return "", resp.text[:200]

    @staticmethod
    def _sleep(attempt):
        # Exponential backoff: 1s, 2s, 4s, 8s ...
        time.sleep(2 ** attempt)
