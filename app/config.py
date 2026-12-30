import os

class Config:
    HOST = os.getenv("HOST", "0.0.0.0")
    PORT = int(os.getenv("PORT", "8000"))
    DEBUG = os.getenv("DEBUG", "false").lower() == "true"
    DEFAULT_CRYPTO = os.getenv("DEFAULT_CRYPTO", "BTCUSDT")
    DEFAULT_EQUITY = os.getenv("DEFAULT_EQUITY", "AAPL")
    BINANCE_WS_URL = "wss://stream.binance.com:9443/ws"
    MAX_TICKS_BUFFER = int(os.getenv("MAX_TICKS_BUFFER", "2000"))
    MAX_ORDERBOOK_DEPTH = int(os.getenv("MAX_ORDERBOOK_DEPTH", "20"))
    MAX_WS_CONNECTIONS = int(os.getenv("MAX_WS_CONNECTIONS", "100"))
    MAX_WS_MSG_BYTES = int(os.getenv("MAX_WS_MSG_BYTES", "4096"))
    LANGFUSE_HOST = os.getenv("LANGFUSE_HOST", "http://langfuse-web.apps.svc.cluster.local:3000")
    LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")
    LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")
    LANGFUSE_EXTERNAL_URL = os.getenv("LANGFUSE_EXTERNAL_URL", "https://langfuse.home.gilbertopina.com")

