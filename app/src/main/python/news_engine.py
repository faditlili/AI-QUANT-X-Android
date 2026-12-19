"""Optional public RSS headline risk filter. Disabled by default."""
import aiohttp, asyncio, logging, re, time
import config
from rss_safe import MAX_FEED_CHARS, parse_rss

log=logging.getLogger(__name__)
FAILURE_RETRY_SECONDS=60   # after a total feed failure do not retry (10s timeouts!) for every symbol of a scan
STALE_AFTER_REFRESHES=6    # headlines older than this many refresh periods are no longer reported as available

FEEDS=("https://www.coindesk.com/arc/outboundfeeds/rss/","https://cointelegraph.com/rss")
RISK_WORDS=("hack","exploit","lawsuit","bankruptcy","ban","fraud","scam","اختراق","حظر","إفلاس")  # kept: public name

# English risk words are matched as WHOLE WORDS (with common inflections). The old substring test flagged
# "Bank of America" / "Urban" (ban), "Exploitation", "Hackathon", etc. Arabic terms keep substring matching
# because Arabic attaches prefixes (ال، و، ب) directly to the word.
_RISK_EN=re.compile(
    r"\b(?:hack(?:s|ed|er|ers|ing)?|exploit(?:s|ed|ing)?|lawsuits?|bankrupt(?:cy|cies)?|"
    r"ban(?:s|ned|ning)?|fraud(?:s)?|fraudulent|scam(?:s|med|mer|mers)?)\b", re.IGNORECASE)
_RISK_AR=tuple(w for w in RISK_WORDS if not w.isascii())

# Ticker -> names used in headlines. A headline about "Bitcoin" never contains "BTC" literally.
COIN_ALIASES={
    "BTC":("bitcoin",),"ETH":("ethereum","ether"),"BNB":("bnb chain","binance coin"),"SOL":("solana",),
    "XRP":("ripple",),"ADA":("cardano",),"AVAX":("avalanche",),"DOGE":("dogecoin",),"DOT":("polkadot",),
    "LINK":("chainlink",),"POL":("polygon",),"TON":("toncoin","the open network"),"SHIB":("shiba inu",),
    "LTC":("litecoin",),"BCH":("bitcoin cash",),"UNI":("uniswap",),"NEAR":("near protocol",),
    "APT":("aptos",),"ICP":("internet computer",),"SUI":("sui network",),"ARB":("arbitrum",),
    "OP":("optimism",),"INJ":("injective",),"ATOM":("cosmos",),"FIL":("filecoin",),"STX":("stacks",),
    "IMX":("immutable",),"RENDER":("render network",),"FET":("fetch.ai",),"WLD":("worldcoin",),
    "TRX":("tron",),"ETC":("ethereum classic",),"XLM":("stellar",),"HBAR":("hedera",),"AAVE":("aave",),
    "ALGO":("algorand",),"VET":("vechain",),"CRV":("curve finance",),"LDO":("lido",),"SEI":("sei network",),
    "TIA":("celestia",),"RUNE":("thorchain",),"GALA":("gala games",),"SAND":("the sandbox",),
    "MANA":("decentraland",),"AXS":("axie infinity",),"ENA":("ethena",),"ONDO":("ondo finance",),
    "PEPE":("pepe coin",),
}
_QUOTES=("USDT","USDC","BUSD","FDUSD")

def _base_ticker(symbol):
    base=str(symbol or "").upper()
    for q in _QUOTES:
        if base.endswith(q) and len(base)>len(q):
            base=base[:-len(q)]; break
    return re.sub(r"^(?:1000000|1000|1M)(?=[A-Z])","",base)   # 1000PEPEUSDT -> PEPE

def _symbol_matchers(symbol):
    """(ticker_regex, alias_regex) for one symbol. Tickers match UPPERCASE whole words only (so 'near' or
    'link' in ordinary prose never matches); aliases match case-insensitively as whole phrases."""
    base=_base_ticker(symbol)
    if len(base)<2: return None,None
    t=re.compile(r"(?<![A-Za-z0-9])\$?"+re.escape(base)+r"(?![A-Za-z0-9])")
    names=COIN_ALIASES.get(base,())
    a=re.compile(r"\b(?:"+"|".join(re.escape(n) for n in names)+r")\b",re.IGNORECASE) if names else None
    return t,a

def mentions_symbol(title,symbol):
    """True only if the headline really refers to this coin (whole-word ticker or known name)."""
    t,a=_symbol_matchers(symbol)
    if t is None: return False
    return bool(t.search(title) or (a and a.search(title)))

def is_risk_headline(title):
    low=title.lower()
    return bool(_RISK_EN.search(title) or any(w in low for w in _RISK_AR))

class NewsEngine:
    def __init__(self):
        self.session=None; self.updated=0; self.items=[]; self.retry_at=0.0
        self._refresh_lock=asyncio.Lock(); self._close_lock=asyncio.Lock(); self._closing=False

    async def start(self):
        if self._closing:
            return
        if config.NEWS_ENABLED and (self.session is None or self.session.closed):
            self.session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=config.NEWS_TIMEOUT_SECONDS))

    async def refresh(self):
        if not config.NEWS_ENABLED or self._closing:
            return
        observed_updated=self.updated
        async with self._refresh_lock:
            if self._closing:
                return
            # Concurrent callers that observed the same stale snapshot share one feed cycle.
            if self.updated != observed_updated:
                return
            await self.start()
            if self.session is None or self.session.closed:
                return
            collected=[]; succeeded=0
            for url in FEEDS:
                try:
                    async with self.session.get(url) as r:
                        if r.status==200:
                            declared=getattr(r,"content_length",None)
                            if isinstance(declared,int) and declared>MAX_FEED_CHARS:
                                raise ValueError("RSS feed too large")
                            root=parse_rss(await r.text())
                            for item in root.findall(".//item"):
                                title=(item.findtext("title") or "")[:300]
                                collected.append(title)
                            succeeded+=1
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("News feed failed %s: %s",url,exc)
            if succeeded:
                self.items=collected[:40]; self.updated=time.time(); self.retry_at=0.0
            else:
                # Every feed failed. Keep the last good headlines and do NOT stamp the data as fresh: an outage
                # must never be reported as "no risky news". Back off so a scan of many symbols does not wait
                # out the feed timeouts once per symbol.
                self.retry_at=time.time()+FAILURE_RETRY_SECONDS

    def _fresh(self):
        """True while the headlines are recent enough to be reported as available."""
        return bool(self.updated) and time.time()-self.updated<=config.NEWS_REFRESH_SECONDS*STALE_AFTER_REFRESHES

    async def get_news_risk(self,symbol=None):
        if config.NEWS_ENABLED and time.time()-self.updated>config.NEWS_REFRESH_SECONDS and time.time()>=self.retry_at:
            await self.refresh()
        available=bool(config.NEWS_ENABLED and self._fresh())
        if not available:
            return {"available":False,"risk":0.0,"summary":""}   # no usable data = no opinion, flagged as unavailable
        relevant=[x for x in self.items if not symbol or mentions_symbol(x,symbol)]
        hits=sum(is_risk_headline(x) for x in relevant)
        risk=min(1.0,hits/max(1,len(relevant))) if relevant else 0.0
        return {"available":True,"risk":risk,"summary":" | ".join(relevant[:3])}

    def get_status(self):
        return {"enabled":config.NEWS_ENABLED,"items":len(self.items),"updated":self.updated}

    async def close(self):
        """Serialize shutdown with refresh so no RSS request outlives its session."""
        async with self._close_lock:
            self._closing=True
            try:
                async with self._refresh_lock:
                    if self.session:
                        await self.session.close()
                        self.session=None
            finally:
                self._closing=False
