# -*- coding: utf-8 -*-
"""挂机机器人：按功能域拆分为 Mixin，组装为 SnowLumaBot。"""

from .base import BaseMixin
from .messaging import MessagingMixin
from .sect import SectMixin
from .bounty import BountyMixin
from .cooldown import CooldownMixin
from .dual import DualMixin
from .realm import RealmMixin
from .market import MarketMixin
from .herb import HerbMixin
from .daily import DailyMixin
from .custom import CustomCommandsMixin


class SnowLumaBot(
    BaseMixin,
    MessagingMixin,
    SectMixin,
    BountyMixin,
    CooldownMixin,
    DualMixin,
    RealmMixin,
    MarketMixin,
    HerbMixin,
    DailyMixin,
    CustomCommandsMixin,
):
    pass
