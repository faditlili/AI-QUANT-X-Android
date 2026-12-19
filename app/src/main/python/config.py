"""Safe configuration: public market data + virtual paper simulation only."""
import os
import math
import secrets
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _bool(name, default):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _number(name, default, cast):
    raw = os.getenv(name, default)
    try:
        return cast(str(raw).strip())
    except (TypeError, ValueError):
        raise ValueError("%s must be %s, got %r (use a dot for decimals, e.g. 2.5)"
                         % (name, "a whole number" if cast is int else "a number", raw)) from None


def _int(name, default):
    return _number(name, default, int)


def _float(name, default):
    return _number(name, default, float)


APP_NAME = "AI QUANT X"
APP_VERSION = "7.2.1"
PAPER_MODE = True
# The old /legacy page loads third-party scripts (unpinned CDN) into the authenticated origin: opt-in only.
ENABLE_LEGACY_DASHBOARD = _bool("ENABLE_LEGACY_DASHBOARD", False)
TRADING_MODE = "PAPER SIMULATION"

HOST = os.getenv("HOST", "0.0.0.0")
PORT = _int("PORT", "8080")
DB_PATH = os.getenv("DB_PATH", "/data/ai_quant_x.db")

BINANCE_SPOT_BASE_URL = "https://api.binance.com"
BINANCE_FUTURES_BASE_URL = "https://fapi.binance.com"
SPOT_EXCHANGE_INFO_PATH = "/api/v3/exchangeInfo"
FUTURES_EXCHANGE_INFO_PATH = "/fapi/v1/exchangeInfo"
SPOT_KLINES_PATH = "/api/v3/klines"
FUTURES_KLINES_PATH = "/fapi/v1/klines"
SPOT_TICKER_24H_PATH = "/api/v3/ticker/24hr"
FUTURES_TICKER_24H_PATH = "/fapi/v1/ticker/24hr"
SPOT_PRICE_PATH = "/api/v3/ticker/price"
FUTURES_PRICE_PATH = "/fapi/v1/ticker/price"

_DEFAULT_SYMBOLS = (
    "BTCUSDT,ETHUSDT,BNBUSDT,SOLUSDT,XRPUSDT,ADAUSDT,AVAXUSDT,DOGEUSDT,DOTUSDT,LINKUSDT,"
    "POLUSDT,TONUSDT,SHIBUSDT,LTCUSDT,BCHUSDT,UNIUSDT,NEARUSDT,APTUSDT,ICPUSDT,SUIUSDT,"
    "ARBUSDT,OPUSDT,INJUSDT,ATOMUSDT,FILUSDT,STXUSDT,IMXUSDT,RENDERUSDT,FETUSDT,WLDUSDT,"
    "TRXUSDT,ETCUSDT,XLMUSDT,HBARUSDT,AAVEUSDT,ALGOUSDT,VETUSDT,CRVUSDT,LDOUSDT,SEIUSDT,"
    "TIAUSDT,RUNEUSDT,GALAUSDT,SANDUSDT,MANAUSDT,AXSUSDT,ENAUSDT,ONDOUSDT,PEPEUSDT,1000PEPEUSDT"
)
BASE_SYMBOLS = tuple(s.strip().upper() for s in os.getenv("SYMBOLS", _DEFAULT_SYMBOLS).split(",") if s.strip())
# SYMBOLS can be replaced at runtime by the symbol scanner; BASE_SYMBOLS never changes.
SYMBOLS = BASE_SYMBOLS
USE_SYMBOL_SCANNER = _bool("USE_SYMBOL_SCANNER", True)
SYMBOL_SCAN_REFRESH_SECONDS = _int("SYMBOL_SCAN_REFRESH_SECONDS", "43200")

MARKET_SOURCES = ("spot", "futures")
DIRECTION_SYMBOLS = ("BTCUSDT", "ETHUSDT")
TIMEFRAMES = ("15m", "1h", "4h")
PRIMARY_TIMEFRAME = "1h"
KLINE_LIMIT = 200
MIN_CANDLES_REQUIRED = 60
MIN_24H_VOLUME_USDT = _float("MIN_24H_VOLUME_USDT", "5000000")

# Liquidity-aware slippage: scales SLIPPAGE_BPS by the symbol's own 24h USDT volume instead of using one flat
# number for every coin (a $50M/day market and a $5M/day micro-cap do not fill the same way). Tiers are sorted
# highest volume first; the first one the symbol's volume clears wins. Deliberately coarse/conservative bands —
# this is a model, not measured fills. Set LIQUIDITY_SLIPPAGE_ENABLED=false to go back to the old flat behaviour.
LIQUIDITY_SLIPPAGE_ENABLED = _bool("LIQUIDITY_SLIPPAGE_ENABLED", True)
LIQUIDITY_VOLUME_TIERS = (
    (200_000_000, 0.6),   # BTC/ETH-class majors: real spreads are typically tighter than the old flat default
    (20_000_000, 1.0),    # roughly what the old flat SLIPPAGE_BPS already assumed
    (5_000_000, 2.0),     # near MIN_24H_VOLUME_USDT, the live scanner's own minimum
    (1_000_000, 4.0),
    (0, 8.0),             # thin markets, or symbols only reachable in a manual/backtest run below the live floor
)
MAX_SYMBOLS_TO_SCAN = _int("MAX_SYMBOLS_TO_SCAN", "50")   # only used when FULL_UNIVERSE_SCAN is off (legacy fixed list)
# Full-universe scanning: every eligible USDT market of Spot and of USDT-M Futures is analyzed over successive
# scan passes (rotating, persisted cursor). The movers list from symbol_scanner is analyzed first (priority) but
# never replaces the universe. Set FULL_UNIVERSE_SCAN=false to restore the old fixed top-50 behaviour.
FULL_UNIVERSE_SCAN = _bool("FULL_UNIVERSE_SCAN", True)
# Shadow mode: log regime / volatility / reversal engine output for every analysis. Never influences decisions.
SHADOW_INTEL = _bool("SHADOW_INTEL", True)
PRIORITY_SYMBOLS_MAX = _int("PRIORITY_SYMBOLS_MAX", "15")
STALE_SYMBOL_SECONDS = _int("STALE_SYMBOL_SECONDS", "21600")
EXCLUDED_SYMBOLS = set()
EXCLUDED_KEYWORDS = ("UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT")

SCAN_INTERVAL_SECONDS = _int("SCAN_INTERVAL_SECONDS", "180")
MAX_SCAN_DURATION_SECONDS = _int("MAX_SCAN_DURATION_SECONDS", "150")
MAX_CONCURRENT_REQUESTS = 3
# Request budget: at most this many HTTP requests to Binance per rolling 60 s (Binance allows far more; this keeps a
# full-universe scan well clear of any ban). Requests above it wait, they are not dropped.
MAX_REQUESTS_PER_MINUTE = _int("MAX_REQUESTS_PER_MINUTE", "600")
MAX_OPEN_POSITIONS = 5
CORRELATION_MAX = _float("CORRELATION_MAX", "0.85")
PAIR_LOCK_AFTER_STOPLOSS_MIN = _int("PAIR_LOCK_AFTER_STOPLOSS_MIN", "120")
USE_BTC_COMPASS = _bool("USE_BTC_COMPASS", True)
USE_ROLLING_VWAP = _bool("USE_ROLLING_VWAP", True)
STRICT_HTF_CONFIRM = _bool("STRICT_HTF_CONFIRM", False)
MAX_SAME_SIDE = _int("MAX_SAME_SIDE", "3")

MIN_SIGNAL_SCORE = 50
SIGNAL_COOLDOWN_SECONDS = 3600
POSITION_CHECK_SECONDS = _int("POSITION_CHECK_SECONDS", "15")

# Entry is taken at the live price. If price moved more than this many ATR away
# from the closed candle the setup is considered stale and skipped.
ENTRY_MAX_DRIFT_ATR = _float("ENTRY_MAX_DRIFT_ATR", "1.0")

TAKER_LONG_MIN = 0.45
TAKER_SHORT_MAX = 0.55
FEAR_GREED_MAX_LONG = 80
FEAR_GREED_MIN_SHORT = 20
BREADTH_MIN_LONG = 30.0
BREADTH_MAX_SHORT = 70.0

CONFLICT_MIN_SCORE_GAP = _int("CONFLICT_MIN_SCORE_GAP", "15")
SOFT_FILTER_PENALTY = 10
MAX_SOFT_FILTER_FAILS = 2
HIGH_VOL_MIN_SCORE = 65
COUNTER_TREND_MIN_SCORE = 65

USE_VOLUME_ANOMALY_FILTER = True
USE_ORDER_BOOK_FILTER = True

# --- Local research data collectors ---
TRAINING_DATA_ENABLED = _bool("TRAINING_DATA_ENABLED", True)
TRAINING_DATA_INTERVAL_SECONDS = _int("TRAINING_DATA_INTERVAL_SECONDS", "300")
ML2_RESEARCH_ENABLED = _bool("ML2_RESEARCH_ENABLED", True)
ML2_ENABLED = _bool("ML2_ENABLED", False)  # Research evidence alone never enables trade filtering.
ML2_RESEARCH_INTERVAL_SECONDS = _int("ML2_RESEARCH_INTERVAL_SECONDS", "21600")
ML2_RESEARCH_START_DELAY_SECONDS = _int("ML2_RESEARCH_START_DELAY_SECONDS", "900")
ML2_RESEARCH_RETRY_SECONDS = _int("ML2_RESEARCH_RETRY_SECONDS", "1800")
ML2_RESEARCH_WARMUP = _int("ML2_RESEARCH_WARMUP", "120")
ML2_RESEARCH_MIN_SELECTED = _int("ML2_RESEARCH_MIN_SELECTED", "100")
ML2_RESEARCH_N_BOOT = _int("ML2_RESEARCH_N_BOOT", "2000")
ML2_RESEARCH_EDGE_FEATURES = _bool("ML2_RESEARCH_EDGE_FEATURES", True)
EDGE_ENABLED = _bool("EDGE_ENABLED", True)

# --- ML & Sentiment Filters ---
# The ML filter switches itself off (neutral) unless the trained model proves an
# out-of-sample edge. See ml_filter.py.
USE_ML_FILTER = _bool("USE_ML_FILTER", True)  # Train by default; only a validated out-of-sample model may filter signals.
ML_CONFIDENCE_THRESHOLD = 0.55
ML_NEUTRAL_THRESHOLD = 0.45
ML_HORIZON_CANDLES = _int("ML_HORIZON_CANDLES", "4")
ML_MIN_ACCURACY = _float("ML_MIN_ACCURACY", "0.52")
ML_RETRAIN_DAYS = _int("ML_RETRAIN_DAYS", "7")
ML_TRAIN_SYMBOLS = tuple(s.strip().upper() for s in os.getenv(
    "ML_TRAIN_SYMBOLS", "BTCUSDT,ETHUSDT,BNBUSDT,SOLUSDT,XRPUSDT").split(",") if s.strip())
ML_MODEL_PATH = os.getenv("ML_MODEL_PATH", os.path.join(os.path.dirname(DB_PATH) or ".", "model.pkl"))

USE_SENTIMENT_FILTER = True
SENTIMENT_BEARISH_BLOCK = -0.4
SENTIMENT_BULLISH_BLOCK = 0.4

STRATEGIES = tuple(s.strip() for s in os.getenv(
    "STRATEGIES", "trend,mean_reversion,breakout,dip_buyer").split(",") if s.strip())
HIGH_VOL_PERCENTILE = 95
TREND_ADX_MIN = 22
RANGE_ADX_MAX = 20

TRAILING_ENABLED = _bool("TRAILING_ENABLED", True)
BREAKEVEN_AT_R = 1.0
TRAIL_START_R = 2.0
TRAIL_DISTANCE_R = 0.8

MAX_CONSECUTIVE_LOSSES = 4
LOSS_STREAK_PAUSE_SECONDS = 6 * 3600
MAX_DRAWDOWN_PCT = 15.0
DRAWDOWN_PAUSE_SECONDS = 24 * 3600

# A strategy with MAX_CONSECUTIVE_LOSSES losses in a row is paused for this long, then retried.
STRATEGY_PAUSE_SECONDS = int(os.getenv("STRATEGY_PAUSE_SECONDS", str(6 * 3600)))
# Kelly sizing needs a meaningful sample before it replaces the fixed risk per trade.
BRAIN_MIN_TRADES = _int("BRAIN_MIN_TRADES", "30")

BACKTEST_CANDLES = _int("BACKTEST_CANDLES", "2000")
BACKTEST_INTERVAL = "1h"
DASHBOARD_KEY = os.getenv("DASHBOARD_KEY", "")
CSRF_SECRET = os.getenv("CSRF_SECRET", "").strip() or secrets.token_urlsafe(32)

# --- Auto-Tune (tuned on the first part of the history, validated on the unseen last part) ---
AUTOTUNE_MIN_TRADES = _int("AUTOTUNE_MIN_TRADES", "8")
AUTOTUNE_MIN_PROFIT_FACTOR = _float("AUTOTUNE_MIN_PROFIT_FACTOR", "1.1")
AUTOTUNE_MAX_DRAWDOWN_PCT = _float("AUTOTUNE_MAX_DRAWDOWN_PCT", "25")
AUTOTUNE_TEST_FRACTION = _float("AUTOTUNE_TEST_FRACTION", "0.3")
AUTOTUNE_TEST_MIN_TRADES = _int("AUTOTUNE_TEST_MIN_TRADES", "10")
AUTOTUNE_TEST_MIN_PROFIT_FACTOR = _float("AUTOTUNE_TEST_MIN_PROFIT_FACTOR", "1.2")

INITIAL_BALANCE = _float("INITIAL_BALANCE", "200")
RISK_PER_TRADE_PCT = _float("RISK_PER_TRADE_PCT", "2.0")
MAX_PORTFOLIO_RISK_PCT = _float("MAX_PORTFOLIO_RISK_PCT", "10.0")
MAX_ALLOCATION_PCT = _float("MAX_ALLOCATION_PCT", "100.0")
DAILY_LOSS_LIMIT_PCT = _float("DAILY_LOSS_LIMIT_PCT", "3.0")

MAX_DIRECTIONAL_HEAT_PCT = _float("MAX_DIRECTIONAL_HEAT_PCT", "10.0")
# Kept for backward compatibility only. The aggregate cap is MAX_PORTFOLIO_RISK_PCT (hard ceiling 10%);
# the old default of 20% silently allowed double the specified limit and is no longer honoured.
MAX_TOTAL_HEAT_PCT = min(_float("MAX_TOTAL_HEAT_PCT", "10.0"), MAX_PORTFOLIO_RISK_PCT)

# --- Futures simulation (isolated margin). Leverage 1 = fully collateralised. ---
FUTURES_LEVERAGE = _float("FUTURES_LEVERAGE", "1")
MAINTENANCE_MARGIN_RATE = _float("MAINTENANCE_MARGIN_RATE", "0.005")
FUNDING_ENABLED = _bool("FUNDING_ENABLED", True)
REQUIRE_SYMBOL_RULES = _bool("REQUIRE_SYMBOL_RULES", True)   # refuse trades whose exchange rules are unknown

# --- Data safety ---
PRICE_MAX_AGE_SECONDS = _float("PRICE_MAX_AGE_SECONDS", "30")    # WebSocket price older than this is ignored
DATA_STALE_SECONDS = _float("DATA_STALE_SECONDS", "300")         # no fresh prices this long -> block new entries
SYMBOL_INFO_TTL_SECONDS = _int("SYMBOL_INFO_TTL_SECONDS", "21600")
KLINE_CACHE_SECONDS = _float("KLINE_CACHE_SECONDS", "20")


def _ws_url(url):
    """Rewrite retired USDⓈ-M futures market-stream paths while preserving query strings.

    Binance moved market streams under /market on 2026-04-23. Both raw (/ws) and
    combined (/stream) legacy URLs may remain in operator environment variables.
    """
    from urllib.parse import urlsplit, urlunsplit

    try:
        parts = urlsplit(url)
    except (TypeError, ValueError):
        return url
    if (parts.scheme not in ("ws", "wss")
            or (parts.hostname or "").lower() != "fstream.binance.com"):
        return url
    path = parts.path
    if path == "/ws" or path.startswith("/ws/"):
        path = "/market" + path
    elif path == "/stream" or path.startswith("/stream/"):
        path = "/market" + path
    else:
        return url
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


# !miniTicker@arr replaces the deprecated !ticker@arr; both carry the symbol ("s") and last price ("c") we read.
WS_URL = _ws_url(os.getenv("BINANCE_WS_URL", "wss://fstream.binance.com/market/ws/!miniTicker@arr"))

# --- Dashboard security ---
ALLOW_INSECURE_DASHBOARD = _bool("ALLOW_INSECURE_DASHBOARD", False)  # allow control POSTs without DASHBOARD_KEY
TRUSTED_PROXY = _bool("TRUSTED_PROXY", True)                          # behind Railway's proxy: use last X-Forwarded-For hop

FEE_RATE = 0.0004
FEE_RATE_SPOT = 0.001
MIN_NOTIONAL_USDT = 10.0


def fee_rate(source):
    return FEE_RATE if source == "futures" else FEE_RATE_SPOT


SLIPPAGE_BPS = 5.0
BACKTEST_SPREAD_BPS = _float("BACKTEST_SPREAD_BPS", "0.0")  # full bid/ask spread estimate; 0 = unavailable
ATR_STOP_MULTIPLIER = 2.0
MIN_TARGET_PCT = 0.5
REWARD_RISK_RATIO = 2.0
MAX_NEWS_RISK = 0.70

EMA_FAST, EMA_MEDIUM, EMA_SLOW = 9, 21, 50
RSI_PERIOD, ATR_PERIOD, ADX_PERIOD, VOLUME_SMA_PERIOD = 14, 14, 14, 20

NEWS_ENABLED = _bool("NEWS_ENABLED", False)
NEWS_REFRESH_SECONDS = 300
NEWS_TIMEOUT_SECONDS = 10

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "") or os.getenv("TELEGRAM_ADMIN_ID", "")
HTTP_TIMEOUT_SECONDS = 12
HTTP_RETRY_ATTEMPTS = 2
USER_AGENT = "AI-QUANT-X-Paper/7.2"
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

USE_FUNDING_RATE_FILTER = _bool("USE_FUNDING_RATE_FILTER", True)
MAX_LONG_FUNDING_RATE = 0.0005
MIN_SHORT_FUNDING_RATE = -0.0005

USE_SESSION_FILTER = _bool("USE_SESSION_FILTER", False)
LONDON_OPEN = 7
NEW_YORK_OPEN = 12
SESSION_END = 21

SCALE_OUT_ENABLED = _bool("SCALE_OUT_ENABLED", True)
SCALE_OUT_R = 1.0
SCALE_OUT_PCT = 0.5


# Safe ranges for values an operator can set through environment variables. A typo such as SCAN_INTERVAL_SECONDS=0
# would otherwise hammer Binance until the IP is banned, and INITIAL_BALANCE<=0 or DAILY_LOSS_LIMIT_PCT<=0 would
# silently disable trading.
_LIMITS = (
    ("PORT", 1, 65535), ("MAX_REQUESTS_PER_MINUTE", 30, 2000), ("SCAN_INTERVAL_SECONDS", 30, 86400), ("POSITION_CHECK_SECONDS", 5, 3600),
    ("MAX_SCAN_DURATION_SECONDS", 10, 3600), ("SYMBOL_SCAN_REFRESH_SECONDS", 300, 604800),
    ("KLINE_CACHE_SECONDS", 0, 600), ("MAX_SYMBOLS_TO_SCAN", 1, 300), ("MIN_24H_VOLUME_USDT", 0, 1e12),
    ("INITIAL_BALANCE", 10, 1e9), ("DAILY_LOSS_LIMIT_PCT", 0.1, 100), ("ML_MIN_ACCURACY", 0.5, 0.99),
    ("CORRELATION_MAX", 0.1, 1.0), ("PRICE_MAX_AGE_SECONDS", 1, 3600), ("DATA_STALE_SECONDS", 10, 86400),
    ("ENTRY_MAX_DRIFT_ATR", 0, 20), ("BACKTEST_CANDLES", 300, 20000), ("ML_HORIZON_CANDLES", 1, 48),
    ("ML_RETRAIN_DAYS", 1, 365), ("SYMBOL_INFO_TTL_SECONDS", 60, 604800), ("PAIR_LOCK_AFTER_STOPLOSS_MIN", 0, 10080),
)



# Android Qwen runs through the in-process JNI model manager, not a localhost server.
# It is advisory-only by default and cannot create entries or override risk controls.
QWEN_ENABLED = True
QWEN_MODE = "advisory"
QWEN_REFRESH_SECONDS = 900
QWEN_MAX_AGE_SECONDS = 2700
QWEN_MAX_HEADLINES = 12
QWEN_MIN_CONFIDENCE = 0.60
QWEN_FAILURE_THRESHOLD = 3
QWEN_BREAKER_SECONDS = 60
QWEN_SUMMARY_LANGUAGE = "ar"
QWEN_MAX_TOKENS = 160


def validate_config():
    if not PAPER_MODE:
        raise RuntimeError("This build is paper-simulation only.")
    if not isinstance(CSRF_SECRET, str) or len(CSRF_SECRET) < 32:
        raise ValueError("CSRF_SECRET must contain at least 32 characters.")
    if not SYMBOLS:
        raise ValueError("SYMBOLS cannot be empty.")
    if not 0 < MAX_PORTFOLIO_RISK_PCT <= 10:
        raise ValueError("Aggregate portfolio risk must be in (0, 10] (specification hard limit).")
    if not 1 <= FUTURES_LEVERAGE <= 20:
        raise ValueError("FUTURES_LEVERAGE must be in [1, 20].")
    if not 0 <= MAINTENANCE_MARGIN_RATE < 0.5:
        raise ValueError("MAINTENANCE_MARGIN_RATE must be in [0, 0.5).")
    if MAX_SAME_SIDE < 1 or MAX_OPEN_POSITIONS < 1:
        raise ValueError("MAX_SAME_SIDE and MAX_OPEN_POSITIONS must be >= 1.")
    unknown = [x for x in STRATEGIES if x not in ("trend", "mean_reversion", "breakout", "dip_buyer")]
    if unknown:
        raise ValueError("Unknown strategies: %s" % ", ".join(unknown))
    if not 0 < RISK_PER_TRADE_PCT <= MAX_PORTFOLIO_RISK_PCT:
        raise ValueError("Invalid per-position risk.")
    if not 0 < MAX_ALLOCATION_PCT <= 100:
        raise ValueError("Invalid allocation cap.")
    if not isinstance(SCALE_OUT_R, (int, float)) or not math.isfinite(SCALE_OUT_R) or SCALE_OUT_R <= 0:
        raise ValueError("SCALE_OUT_R must be a positive finite number.")
    if not isinstance(SCALE_OUT_PCT, (int, float)) or not math.isfinite(SCALE_OUT_PCT) or not 0 < SCALE_OUT_PCT < 1:
        raise ValueError("SCALE_OUT_PCT must be strictly between 0 and 1.")
    if not math.isfinite(BACKTEST_SPREAD_BPS) or not 0 <= BACKTEST_SPREAD_BPS < 10000:
        raise ValueError("BACKTEST_SPREAD_BPS must be finite and in [0, 10000).")
    if not 0 < MAX_DIRECTIONAL_HEAT_PCT <= MAX_TOTAL_HEAT_PCT:
        raise ValueError("Directional heat must be in (0, MAX_TOTAL_HEAT_PCT].")
    if not 0 < AUTOTUNE_TEST_FRACTION < 0.6:
        raise ValueError("AUTOTUNE_TEST_FRACTION must be in (0, 0.6).")
    tiers = LIQUIDITY_VOLUME_TIERS
    if any(tiers[i][0] <= tiers[i + 1][0] for i in range(len(tiers) - 1)) or tiers[-1][0] != 0 or any(m <= 0 for _, m in tiers):
        raise ValueError("LIQUIDITY_VOLUME_TIERS must be sorted by strictly decreasing volume, end at 0, and use positive multipliers")
    for name, low, high in _LIMITS:
        value = globals()[name]
        if not (low <= value <= high):          # also rejects NaN
            raise ValueError("%s=%r is outside the safe range [%s, %s]" % (name, value, low, high))
    return True
