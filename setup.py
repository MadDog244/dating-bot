from setuptools import setup
setup(
    name="dating-bot",
    version="1.0",
    install_requires=[
        "python-telegram-bot>=20.0",
        "aiohttp>=3.8.0",
        "aiosqlite>=0.19.0",
    ],
)
