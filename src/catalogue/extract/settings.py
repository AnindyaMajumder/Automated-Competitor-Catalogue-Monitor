# Fixed crawl policy. Tunable values (rate, retries, user agent) come from config.yml.
BOT_NAME = "catalogue"
SPIDER_MODULES = ["catalogue.extract.spider"]
ROBOTSTXT_OBEY = True
AUTOTHROTTLE_ENABLED = True
FEED_EXPORT_ENCODING = "utf-8"
TELNETCONSOLE_ENABLED = False
LOG_LEVEL = "INFO"
