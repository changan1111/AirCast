from .meta import Facebook, Instagram
from .x import X
from .youtube import YouTube

ADAPTERS = {"youtube": YouTube(), "facebook": Facebook(), "instagram": Instagram(), "x": X()}
PLATFORMS = list(ADAPTERS)


def adapter(platform):
    return ADAPTERS[platform]
