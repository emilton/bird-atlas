"""Bird Atlas recorder defaults shared by the native kit and container."""
def station_config(data, profile, *, sources, streams, model=None):
    return {
        "main": {"name": "Bird Atlas"},
        "models": {"enabled": ["birdnet"]},
        "birdnet": {"locale": "en-us", **(model or {}),
                    "threshold": profile["threshold"], "overlap": profile["overlap_s"]},
        "realtime": {"audio": {"source": "", "sources": sources,
                               "export": {"enabled": True, "path": str(data / "clips"), "type": "wav",
                                          "retention": {"policy": "none"}}},
                     "rtsp": {"streams": streams},
                     "dynamicthreshold": {"enabled": False},
                     "weather": {"provider": "none"},
                     "dashboard": {"thumbnails": {"summary": False, "recent": False}},
                     "species": {"config": {k.lower(): {"threshold": v}
                                            for k, v in profile["species_thresholds"].items()}}},
        "sentry": {"enabled": False},
        "output": {"sqlite": {"enabled": True, "path": str(data / "observations.db")}},
    }
