import logging

from .bot import App
from .config import Config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
App(Config.from_env()).run()
