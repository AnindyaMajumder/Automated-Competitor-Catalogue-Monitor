BOT_NAME = "catalogue"
SPIDER_MODULES = ["catalogue.extract.spider"]

# Politeness: one request at a time, ~0.5s apart, backing off if the site slows down.
ROBOTSTXT_OBEY = True
USER_AGENT = "CatalogueMonitor/0.1 (weekly competitor catalogue check; polite crawler)"
CONCURRENT_REQUESTS_PER_DOMAIN = 1
DOWNLOAD_DELAY = 0.5
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 0.5
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0
RETRY_TIMES = 3

FEED_EXPORT_ENCODING = "utf-8"
TELNETCONSOLE_ENABLED = False
LOG_LEVEL = "INFO"
