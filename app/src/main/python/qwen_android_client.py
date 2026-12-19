"""Chaquopy adapter for the pinned on-device Qwen JNI runtime; no network endpoint."""
from __future__ import annotations
import asyncio, json, time
class QwenError(Exception):
    pass

class QwenUnavailable(QwenError):
    pass

class AndroidQwenClient:
    def __init__(self):
        self.calls=0; self.ok_calls=0; self.failures=0; self.last_error=None
        self.last_ok_at=None; self.last_latency=None; self.opened_until=0.0
    @staticmethod
    def _bridge():
        try:
            from java import jclass
            return jclass("com.aiquantx.android.QwenRuntimeBridge")
        except Exception as exc:
            raise QwenUnavailable("Android Qwen JNI bridge unavailable: %s" % exc) from exc
    def available(self):
        if time.monotonic() < self.opened_until: return False
        try: return bool(self._bridge().isModelLoaded())
        except Exception: return False
    def breaker_open(self): return time.monotonic() < self.opened_until
    def status(self):
        try:
            bridge=self._bridge(); loaded=bool(bridge.isModelLoaded()); version=str(bridge.runtimeVersion())
        except Exception as exc: loaded=False; version="unavailable: %s" % exc
        return {"transport":"in-process JNI", "model":"Qwen3.5-2B-Q4_K_M", "loaded":loaded,
                "runtime":version, "available":loaded and not self.breaker_open(), "calls":self.calls,
                "ok_calls":self.ok_calls, "consecutive_failures":self.failures, "last_error":self.last_error,
                "last_ok_at":self.last_ok_at, "last_latency_s":self.last_latency}
    async def chat(self, messages, max_tokens=None, temperature=None):
        if not self.available(): raise QwenUnavailable("Qwen is not loaded; import and load the verified GGUF in Model Manager")
        prompt="\n\n".join("[%s]\n%s" % (m.get("role","user"),m.get("content","")) for m in messages if isinstance(m,dict))
        if not prompt.strip(): raise QwenUnavailable("empty Qwen prompt")
        limit=max(1,min(160,int(max_tokens or 160))); self.calls+=1; started=time.monotonic()
        try:
            raw=await asyncio.wait_for(asyncio.to_thread(self._bridge().generate,prompt,limit),timeout=120)
            result=json.loads(str(raw))
            if not isinstance(result,dict) or result.get("ok") is not True or not isinstance(result.get("text"),str):
                raise QwenUnavailable(str(result.get("code","BAD_RESPONSE")) if isinstance(result,dict) else "BAD_RESPONSE")
            self.failures=0; self.opened_until=0.0; self.ok_calls+=1
            self.last_ok_at=time.time(); self.last_latency=round(time.monotonic()-started,2); self.last_error=None
            return result["text"]
        except asyncio.CancelledError: raise
        except Exception as exc:
            self.failures+=1; self.last_error="%s: %s" % (type(exc).__name__,exc)
            if self.failures>=3: self.opened_until=time.monotonic()+60
            if isinstance(exc,QwenError): raise
            raise QwenUnavailable(self.last_error) from exc
