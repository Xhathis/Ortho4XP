version='1.40.13'
# Sent to the data services (Overpass, Geofabrik, the DEM servers): who
# asks, and where its authors can be found. Not to the imagery providers,
# which get a browser's (O4_Imagery_Utils.user_agent_generic).
user_agent = f"Ortho4XP/{version} (https://github.com/Xhathis/Ortho4XP)"

# GDAL reads remote rasters (USGS and ArcticDEM buckets, ETOPO) through
# /vsicurl/ with no time limit of its own: a connection that stalls without
# closing held a worker, and with it its neighbours, for good (#244).
# These make such a read fail (and be retried a few times) instead.
GDAL_HTTP_OPTIONS = {
    "GDAL_HTTP_CONNECTTIMEOUT": "30",
    "GDAL_HTTP_TIMEOUT": "120",
    "GDAL_HTTP_LOW_SPEED_LIMIT": "1000",  # bytes/s, for ...
    "GDAL_HTTP_LOW_SPEED_TIME": "60",     # ... this many seconds
    "GDAL_HTTP_MAX_RETRY": "4",
    "GDAL_HTTP_RETRY_DELAY": "15",
}


def set_gdal_http_options(environ=None):
    """Put GDAL_HTTP_OPTIONS in the environment (GDAL reads its config
    options there), leaving any value already set."""
    import os
    environ = os.environ if environ is None else environ
    for (key, value) in GDAL_HTTP_OPTIONS.items():
        environ.setdefault(key, value)
