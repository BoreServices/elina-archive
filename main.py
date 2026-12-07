import os

import rum
from dotenv import load_dotenv

from src.core.elina import Elina


def main() -> None:
    load_dotenv()

    intents = rum.Intents.default()
    intents.message_content = True

    bot = Elina(
        prefix=os.environ["PREFIX"],
        database_path=os.environ["DATABASE_PATH"],
        intents=intents,
    )
    bot.run(os.environ["BOT_TOKEN"])


if __name__ == "__main__":
    main()
