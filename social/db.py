import os
from functools import lru_cache
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


@lru_cache
def pool():
    return ConnectionPool(
        os.environ["DATABASE_URL"],
        min_size=0,
        max_size=8,
        timeout=8,
        max_waiting=40,
        max_idle=60,
        kwargs={
            "row_factory": dict_row,
            "connect_timeout": 5,
            "options": "-c statement_timeout=30000 -c idle_in_transaction_session_timeout=60000",
        },
    )


def connect():
    return pool().connection()
