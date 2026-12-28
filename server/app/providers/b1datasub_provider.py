import logging
import httpx
from typing import Any, Dict, Optional

from app.core.database import SessionLocal
from app.models.integration import IntegrationProvider

logger = logging.getLogger(__name__)

_B1_CLIENT = httpx.Client(
    timeout=httpx.Timeout(connect=8.0, read=25.0, write=10.0, pool=10.0),
    limits=httpx.Limits(max_keepalive_connections=20, max_connections=50, keepalive_expiry=60.0),
    follow_redirects=True,
)

_AMBIGUOUS_HINTS = (
    "timeout",
    "timed out",
    "connection error",
    "connection reset",
    "non-json",
    "invalid json",
    "service unavailable",
    "remote protocol",
    "network error",
    "connecterror",
    "readerror",
    "transport",
)


class B1DataSubProvider:
    """Adapter for B1 Data Sub API (https://b1data.com.ng/api/)."""

    DEFAULT_BASE_URL = "https://b1data.com.ng/api"
    NETWORK_MAP = {"mtn": 1, "airtel": 2, "glo": 3, "9mobile": 4}

    def __init__(self, api_key: str | None = None, base_url: str | None = None, db=None):
        _db = db or SessionLocal()
        try:
            db_prov = (
                _db.query(IntegrationProvider)
                .filter(IntegrationProvider.identifier.in_(["b1datasub", "e.g.b1datasub", "b1data"]))
                .first()
            )
            raw_url = base_url or (db_prov.base_url if db_prov and db_prov.base_url else self.DEFAULT_BASE_URL)
            raw_key = api_key if api_key is not None else (db_prov.api_key if db_prov else "")
        finally:
            if db is None:
                _db.close()

        clean_url = str(raw_url or self.DEFAULT_BASE_URL).strip().rstrip("/")
        if not clean_url.endswith("/api"):
            clean_url = f"{clean_url}/api"
        self.base_url = clean_url
        self.api_key = str(raw_key or "").strip()
        self.last_error: str | None = None

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Token {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _json_or_none(self, response: httpx.Response) -> Any:
        try:
            return response.json()
        except Exception:
            return None

    def get_balance(self) -> Optional[float]:
        if not self.api_key:
            self.last_error = "API key is empty"
            return None
        self.last_error = None
        errors: list[str] = []
        for path in ("/user/", "/wallet/balance"):
            url = f"{self.base_url}{path}"
            try:
                resp = _B1_CLIENT.get(url, headers=self._headers())
                data = self._json_or_none(resp)
                if resp.status_code == 200 and isinstance(data, dict):
                    u = data.get("user") if isinstance(data.get("user"), dict) else {}
                    d = data.get("data") if isinstance(data.get("data"), dict) else {}
                    bal = None
                    for container in (u, d, data):
                        for k in ("wallet_balance", "Account_Balance", "account_balance", "balance", "wallet", "user_balance", "amount"):
                            if container.get(k) is not None and str(container.get(k)).strip() != "":
                                bal = container.get(k)
                                break
                        if bal is not None:
                            break
                    if bal is not None:
                        return float(str(bal).replace(",", "").strip())
                    errors.append(f"{path} HTTP 200 (no balance key): {resp.text[:160]}")
                else:
                    errors.append(f"{path} HTTP {resp.status_code}: {resp.text[:140]}")
                logger.warning("B1DataSub get_balance %s HTTP %d: %s", path, resp.status_code, resp.text[:200])
            except Exception as exc:
                errors.append(f"{path} error: {exc}")
                logger.warning("B1DataSub get_balance %s exception: %s", path, exc)
        self.last_error = " | ".join(errors)
        return None

    def _parse_tx_response(self, resp: httpx.Response) -> Dict[str, Any]:
        data = self._json_or_none(resp)
        if resp.status_code >= 500:
            return {"status": "pending", "error": f"B1DataSub HTTP {resp.status_code}"}
        if not isinstance(data, dict):
            if resp.status_code in (200, 201):
                return {"status": "pending", "error": "B1DataSub returned non-JSON response"}
            return {"status": "failed", "error": f"B1DataSub HTTP {resp.status_code}: {resp.text[:200]}"}

        ref = str(data.get("ident") or data.get("id") or data.get("transaction_id") or data.get("reference") or "")
        msg = str(data.get("api_response") or data.get("msg") or data.get("message") or data.get("error") or data.get("detail") or "").strip()
        raw_st = data.get("Status") if data.get("Status") is not None else data.get("status")
        st = str(raw_st if raw_st is not None else "").strip().lower()
        success_flag = data.get("success") is True

        if resp.status_code in (200, 201) and (success_flag or st in ("successful", "success", "delivered", "completed", "true")):
            if st in ("pending", "processing", "queued"):
                return {"status": "pending", "provider_reference": ref, "error": msg}
            return {"status": "success", "provider_reference": ref, "error": msg}
        if st in ("pending", "processing", "queued"):
            return {"status": "pending", "provider_reference": ref, "error": msg}
        return {"status": "failed", "provider_reference": ref, "error": msg or f"B1DataSub HTTP {resp.status_code}"}

    def purchase_network_data(
        self,
        network_id: int,
        phone: str,
        plan_id: str,
        client_request_id: str,
    ) -> Dict[str, Any]:
        if not self.api_key:
            return {"status": "failed", "error": "B1DataSub API key is not configured"}

        clean_plan = str(plan_id).strip()
        if ":" in clean_plan:
            clean_plan = clean_plan.split(":")[-1]

        payload = {
            "network": int(network_id),
            "mobile_number": str(phone).strip(),
            "plan": int(clean_plan) if clean_plan.isdigit() else clean_plan,
            "Ported_number": True,
            "ident": str(client_request_id).strip(),
        }
        url = f"{self.base_url}/data/"
        try:
            resp = _B1_CLIENT.post(url, json=payload, headers=self._headers())
            logger.info("B1DataSub POST /data/ net=%s plan=%s status=%d", network_id, clean_plan, resp.status_code)
            return self._parse_tx_response(resp)
        except Exception as exc:
            logger.error("B1DataSub purchase_network_data exception: %s", exc)
            if any(h in str(exc).lower() for h in _AMBIGUOUS_HINTS):
                return {"status": "pending", "error": f"B1DataSub timeout/error: {exc}"}
            return {"status": "failed", "error": str(exc)}

    def purchase_airtime(
        self,
        network_id: int,
        phone: str,
        amount: float,
        client_request_id: str,
        airtime_type: str = "VTU",
    ) -> Dict[str, Any]:
        if not self.api_key:
            return {"status": "failed", "error": "B1DataSub API key is not configured"}

        payload = {
            "network": int(network_id),
            "mobile_number": str(phone).strip(),
            "amount": amount,
            "Ported_number": True,
            "airtime_type": airtime_type,
        }
        url = f"{self.base_url}/topup/"
        try:
            resp = _B1_CLIENT.post(url, json=payload, headers=self._headers())
            logger.info("B1DataSub POST /topup/ net=%s amount=%s status=%d", network_id, amount, resp.status_code)
            return self._parse_tx_response(resp)
        except Exception as exc:
            logger.error("B1DataSub purchase_airtime exception: %s", exc)
            if any(h in str(exc).lower() for h in _AMBIGUOUS_HINTS):
                return {"status": "pending", "error": f"B1DataSub timeout/error: {exc}"}
            return {"status": "failed", "error": str(exc)}
